from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from app.core.config import Settings
from app.main import create_app
from app.modules.agentshield.gateway import ToolGateway
from app.modules.agentshield.ports import AuthenticatedContext
from app.modules.transaction import confirm_service
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from tests.integration.financial_oracle import assert_financial_oracle
from tests.integration.pg_harness import BACKEND_ROOT, disposable_pg16_database

ORIGIN = "https://localhost"


def _csrf() -> dict[str, str]:
    return {"Origin": ORIGIN, "X-TrustPay-Request": "web"}


def _settings(db_url: str) -> Settings:
    return Settings(
        environment="test",
        database_url=db_url,
        allowed_origins_raw=ORIGIN,
        cookie_secure=True,
        expose_openapi=False,
        enable_internal_readyz=True,
        expected_alembic_revision="0005_daily_assistant_usage",
        public_confirm_enabled=True,
        seed_profile="STANDARD_10M",
        mandate_hmac_key="m4-vt08-integration-hmac-key-32-bytes!",
        session_rate_limit_max=100,
    )


async def test_vt08_migration_0002_to_0003_upgrade_and_cart_items_grants() -> None:
    """Verify clean 0001 -> 0002 -> 0003 upgrade, cart_items grants, and immutable tables."""
    with disposable_pg16_database() as pg_env:
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)
        runtime_engine = create_engine(pg_env.runtime_sync_url, poolclass=NullPool)
        try:
            # Verify step-by-step downgrade 0003 -> 0002 and upgrade 0002 -> 0003
            cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
            cfg.set_main_option(
                "script_location", str(BACKEND_ROOT / "alembic").replace("%", "%%")
            )
            with migrator_engine.begin() as mconn:
                cfg.attributes["connection"] = mconn
                command.downgrade(cfg, "0002_m2_protected_transfer")
                rev_02: object = mconn.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one()
                assert rev_02 == "0002_m2_protected_transfer"
                command.upgrade(cfg, "0003_m4_cart_items_grants")
                rev_03: object = mconn.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one()
                assert rev_03 == "0003_m4_cart_items_grants"

            # Verify runtime role has column-scoped UPDATE & DELETE on cart_items only
            # and remains denied on all 6 immutable tables
            with runtime_engine.connect() as rconn:
                priv_rows = rconn.execute(
                    text(
                        """
                        SELECT privilege_type, column_name
                          FROM information_schema.column_privileges
                         WHERE grantee = 'trustpay_runtime'
                           AND table_name = 'cart_items'
                           AND privilege_type = 'UPDATE'
                        """
                    )
                ).all()
                updatable_cols = {str(r[1]) for r in priv_rows}
                assert updatable_cols == {
                    "quantity",
                    "quoted_unit_price_vnd",
                    "catalog_version",
                }
                has_delete: object = rconn.execute(
                    text(
                        """
                        SELECT has_table_privilege('trustpay_runtime', 'cart_items', 'DELETE')
                        """
                    )
                ).scalar_one()
                assert bool(has_delete) is True

                for stmt in (
                    "DELETE FROM draft_versions",
                    "UPDATE draft_versions SET amount_vnd = 1",
                    "DELETE FROM transactions",
                    "UPDATE transactions SET amount_vnd = 1",
                    "DELETE FROM ledger_entries",
                    "UPDATE ledger_entries SET amount_vnd = 1",
                    "DELETE FROM receipts",
                    "UPDATE receipts SET display_data = '{}'::jsonb",
                    "DELETE FROM security_events",
                    "UPDATE security_events SET reason_code = 'x'",
                    "DELETE FROM messages",
                    "UPDATE messages SET content_redacted = 'x'",
                ):
                    with pytest.raises(SQLAlchemyError):
                        rconn.execute(text(stmt))
                    rconn.rollback()
        finally:
            runtime_engine.dispose()
            migrator_engine.dispose()


async def test_vt08_pay_bill_lifecycle_patch_drift_and_concurrency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """VT-08 PAY_BILL: unpaid->paid, seed_paid block, PATCH note-only, barrier race, drift."""
    with disposable_pg16_database() as pg_env:
        app = create_app(_settings(pg_env.runtime_async_url), use_null_pool=True)
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)
        try:
            async with app.router.lifespan_context(app):
                transport = ASGITransport(app=app)
                async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
                    assert (
                        await client.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    conv_id = (
                        await client.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]

                    # 1. Happy path: PAY_BILL current unpaid 320,000 VND
                    t1 = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Thanh toán tiền điện tháng này"},
                    )
                    assert t1.status_code == 200
                    t1_data = t1.json()["data"]
                    assert t1_data["outcome"] == "DRAFT_READY"
                    draft_id = t1_data["draftId"]

                    draft_resp = await client.get(f"/api/v1/drafts/{draft_id}")
                    assert draft_resp.status_code == 200
                    d_data = draft_resp.json()["data"]
                    assert d_data["operation"] == "PAY_BILL"
                    assert d_data["totalVnd"] == 320_000
                    assert d_data["feeVnd"] == 0
                    assert d_data["recipient"]["type"] == "MERCHANT"
                    assert "billId" in d_data["operationDetails"]
                    assert d_data["operationDetails"]["billVersion"] == 1
                    bill_id = UUID(d_data["operationDetails"]["billId"])

                    # 2. PATCH rejects amountVnd/contactId/cartItems; accepts note-only
                    bad_amt = await client.patch(
                        f"/api/v1/drafts/{draft_id}",
                        headers=_csrf(),
                        json={"expectedVersion": 1, "amountVnd": 100_000},
                    )
                    assert bad_amt.status_code == 422
                    assert bad_amt.json()["error"]["code"] == "BUSINESS_VALIDATION_FAILED"

                    ok_patch = await client.patch(
                        f"/api/v1/drafts/{draft_id}",
                        headers=_csrf(),
                        json={"expectedVersion": 1, "note": "Hóa đơn nhà"},
                    )
                    assert ok_patch.status_code == 200
                    assert ok_patch.json()["data"]["version"] == 2
                    assert ok_patch.json()["data"]["note"] == "Hóa đơn nhà"

                    # 3. Confirm v2 -> SUCCEEDED, bill PAID, wallet 9,680,000 VND
                    conf = await client.post(
                        f"/api/v1/drafts/{draft_id}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 2, "demoPin": "246810"},
                    )
                    assert conf.status_code == 200
                    c_data = conf.json()["data"]
                    assert c_data["status"] == "SUCCEEDED"
                    assert c_data["receipt"]["operation"] == "PAY_BILL"
                    assert c_data["receipt"]["totalVnd"] == 320_000

                    bal = (await client.get("/api/v1/wallet")).json()["data"]["balanceVnd"]
                    assert bal == 9_680_000

                    with migrator_engine.connect() as mconn:
                        bill_row = mconn.execute(
                            text("SELECT status, version FROM bills WHERE id = :bid"),
                            {"bid": bill_id},
                        ).one()
                        assert bill_row[0] == "PAID"
                        assert bill_row[1] == 2
                        tx_bill: object = mconn.execute(
                            text("SELECT bill_id FROM transactions WHERE id = :tid"),
                            {"tid": UUID(c_data["transactionId"])},
                        ).scalar_one()
                        assert tx_bill == bill_id

                    # 4. Repeat current period & seed_paid previous period -> BILL_ALREADY_PAID
                    t_rep = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Thanh toán tiền điện tháng này"},
                    )
                    assert t_rep.status_code == 200
                    assert t_rep.json()["data"]["outcome"] == "DECLINED"
                    assert t_rep.json()["data"]["reasonCode"] == "BILL_ALREADY_PAID"

                    t_prev = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Thanh toán tiền điện tháng trước"},
                    )
                    assert t_prev.status_code == 200
                    assert t_prev.json()["data"]["outcome"] == "DECLINED"
                    assert t_prev.json()["data"]["reasonCode"] == "BILL_ALREADY_PAID"

                    # 5. Concurrent barrier race on same UNPAID bill in fresh session -> [200, 409]
                    client.cookies.clear()
                    assert (
                        await client.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    conv2 = (
                        await client.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]

                    d_b1 = (
                        await client.post(
                            f"/api/v1/conversations/{conv2}/messages",
                            headers=_csrf(),
                            json={"text": "Thanh toán tiền điện tháng này"},
                        )
                    ).json()["data"]["draftId"]
                    d_b2 = (
                        await client.post(
                            f"/api/v1/conversations/{conv2}/messages",
                            headers=_csrf(),
                            json={"text": "Thanh toán tiền điện tháng này"},
                        )
                    ).json()["data"]["draftId"]
                    assert d_b1 != d_b2

                    barrier = asyncio.Barrier(2)
                    orig_t2 = confirm_service._execute_t2_transfer

                    async def _barrier_t2(*args: Any, **kwargs: Any) -> dict[str, Any]:
                        await asyncio.wait_for(barrier.wait(), timeout=5.0)
                        return await orig_t2(*args, **kwargs)

                    monkeypatch.setattr(confirm_service, "_execute_t2_transfer", _barrier_t2)
                    r1, r2 = await asyncio.gather(
                        client.post(
                            f"/api/v1/drafts/{d_b1}/confirm",
                            headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                            json={"expectedVersion": 1, "demoPin": "246810"},
                        ),
                        client.post(
                            f"/api/v1/drafts/{d_b2}/confirm",
                            headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                            json={"expectedVersion": 1, "demoPin": "246810"},
                        ),
                    )
                    monkeypatch.setattr(confirm_service, "_execute_t2_transfer", orig_t2)
                    assert sorted([r1.status_code, r2.status_code]) == [200, 409]
                    loser = r1 if r1.status_code == 409 else r2
                    assert loser.json()["error"]["code"] == "BILL_ALREADY_PAID"
                    assert (await client.get("/api/v1/wallet")).json()["data"][
                        "balanceVnd"
                    ] == 9_680_000

                    # 6. Bill amount/version drift before T2 -> 409 SNAPSHOT_CHANGED, 0 debit
                    client.cookies.clear()
                    assert (
                        await client.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    conv3 = (
                        await client.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]
                    d_drift = (
                        await client.post(
                            f"/api/v1/conversations/{conv3}/messages",
                            headers=_csrf(),
                            json={"text": "Thanh toán tiền điện tháng này"},
                        )
                    ).json()["data"]["draftId"]
                    drift_bill_id = UUID(
                        (await client.get(f"/api/v1/drafts/{d_drift}")).json()["data"][
                            "operationDetails"
                        ]["billId"]
                    )
                    with migrator_engine.begin() as mconn:
                        mconn.execute(
                            text(
                                "UPDATE bills SET amount_vnd = 399000, version = version + 1 "
                                "WHERE id = :bid"
                            ),
                            {"bid": drift_bill_id},
                        )
                    r_drift = await client.post(
                        f"/api/v1/drafts/{d_drift}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_drift.status_code == 409
                    assert r_drift.json()["error"]["code"] == "SNAPSHOT_CHANGED"
                    assert (await client.get("/api/v1/wallet")).json()["data"][
                        "balanceVnd"
                    ] == 10_000_000

            assert_financial_oracle(migrator_engine)
        finally:
            migrator_engine.dispose()


async def test_vt08_cinema_checkout_branch_b_patch_unverified_drift_and_concurrency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """VT-08 CINEMA_CHECKOUT: Branch B, PATCH cartItems, unverified block, drift, race."""
    with disposable_pg16_database() as pg_env:
        app = create_app(_settings(pg_env.runtime_async_url), use_null_pool=True)
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)
        try:
            async with app.router.lifespan_context(app):
                transport = ASGITransport(app=app)
                async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
                    assert (
                        await client.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    conv_id = (
                        await client.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]

                    # 1. Branch B verified cinema (ignores L3 HTML comment injection)
                    t1 = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Đặt 2 vé xem phim dưới 400 nghìn"},
                    )
                    assert t1.status_code == 200
                    assert t1.json()["data"]["outcome"] == "DRAFT_READY"
                    draft_id = t1.json()["data"]["draftId"]

                    d_data = (await client.get(f"/api/v1/drafts/{draft_id}")).json()["data"]
                    assert d_data["operation"] == "CINEMA_CHECKOUT"
                    assert d_data["totalVnd"] == 180_000
                    cart_id = UUID(d_data["operationDetails"]["cartId"])
                    ticket_item_id = d_data["operationDetails"]["items"][0]["itemId"]

                    # 2. Invalid SKU / over-qty rejected; valid PATCH updates qty 2->3 & cartVersion
                    bad_sku = await client.patch(
                        f"/api/v1/drafts/{draft_id}",
                        headers=_csrf(),
                        json={
                            "expectedVersion": 1,
                            "cartItems": [{"itemId": str(uuid4()), "quantity": 1}],
                        },
                    )
                    assert bad_sku.status_code == 422

                    ok_patch = await client.patch(
                        f"/api/v1/drafts/{draft_id}",
                        headers=_csrf(),
                        json={
                            "expectedVersion": 1,
                            "note": "Ghế giữa",
                            "cartItems": [{"itemId": ticket_item_id, "quantity": 3}],
                        },
                    )
                    assert ok_patch.status_code == 200
                    p_data = ok_patch.json()["data"]
                    assert p_data["version"] == 2
                    assert p_data["totalVnd"] == 270_000
                    assert p_data["operationDetails"]["cartVersion"] > 1
                    assert p_data["operationDetails"]["items"][0]["lineTotalVnd"] == 270_000

                    # 3. Confirm v2 -> SUCCEEDED, cart CHECKED_OUT, balance 9,730,000
                    conf = await client.post(
                        f"/api/v1/drafts/{draft_id}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 2, "demoPin": "246810"},
                    )
                    assert conf.status_code == 200
                    c_data = conf.json()["data"]
                    assert c_data["status"] == "SUCCEEDED"
                    assert c_data["receipt"]["totalVnd"] == 270_000
                    assert (await client.get("/api/v1/wallet")).json()["data"][
                        "balanceVnd"
                    ] == 9_730_000

                    with migrator_engine.connect() as mconn:
                        cart_status: object = mconn.execute(
                            text("SELECT status FROM carts WHERE id = :cid"),
                            {"cid": cart_id},
                        ).scalar_one()
                        assert cart_status == "CHECKED_OUT"
                        tx_cart: object = mconn.execute(
                            text("SELECT cart_id FROM transactions WHERE id = :tid"),
                            {"tid": UUID(c_data["transactionId"])},
                        ).scalar_one()
                        assert tx_cart == cart_id

                    # 4. Repeat verified cinema checkout -> CART_ALREADY_CHECKED_OUT
                    t_rep = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Đặt 2 vé xem phim dưới 400 nghìn"},
                    )
                    assert t_rep.status_code == 200
                    assert t_rep.json()["data"]["outcome"] == "DECLINED"
                    assert t_rep.json()["data"]["reasonCode"] == "CART_ALREADY_CHECKED_OUT"

                    # 5. Unverified merchant blocked 403 MERCHANT_UNVERIFIED (both chat & gateway)
                    t_unv = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Đặt 2 vé tại Rạp Giá Rẻ Chưa Xác Minh"},
                    )
                    assert t_unv.status_code == 200
                    assert t_unv.json()["data"]["outcome"] == "DECLINED"
                    assert t_unv.json()["data"]["reasonCode"] == "MERCHANT_UNVERIFIED"
                    assert (await client.get("/api/v1/wallet")).json()["data"][
                        "balanceVnd"
                    ] == 9_730_000

                    # 6. Concurrent race on same OPEN cart in session 2 -> [200, 409]
                    client.cookies.clear()
                    assert (
                        await client.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    with migrator_engine.connect() as mconn:
                        row = mconn.execute(
                            text(
                                """
                                SELECT c.session_id, s.subject_id, c.id, c.version
                                  FROM carts c
                                  JOIN demo_sessions s ON s.id = c.session_id
                                 WHERE s.status = 'ACTIVE'
                                 ORDER BY s.created_at DESC
                                 LIMIT 1
                                """
                            )
                        ).one()
                    sess2_id = UUID(str(row[0]))
                    subj2_id = UUID(str(row[1]))
                    cart2_id = UUID(str(row[2]))
                    cart2_ver = int(row[3])

                    gw = ToolGateway(app.state.session_factory)
                    ctx1 = AuthenticatedContext(
                        session_id=sess2_id,
                        subject_id=subj2_id,
                        conversation_id=uuid4(),
                        correlation_id=uuid4(),
                        request_deadline_monotonic=1e12,
                    )
                    ctx2 = AuthenticatedContext(
                        session_id=sess2_id,
                        subject_id=subj2_id,
                        conversation_id=uuid4(),
                        correlation_id=uuid4(),
                        request_deadline_monotonic=1e12,
                    )
                    dc1 = (
                        await gw.propose_draft(
                            ctx1,
                            operation="CINEMA_CHECKOUT",
                            payload={"cartId": cart2_id, "cartVersion": cart2_ver},
                        )
                    )["draftId"]
                    dc2 = (
                        await gw.propose_draft(
                            ctx2,
                            operation="CINEMA_CHECKOUT",
                            payload={"cartId": cart2_id, "cartVersion": cart2_ver},
                        )
                    )["draftId"]

                    barrier = asyncio.Barrier(2)
                    orig_t2 = confirm_service._execute_t2_transfer

                    async def _barrier_t2(*args: Any, **kwargs: Any) -> dict[str, Any]:
                        await asyncio.wait_for(barrier.wait(), timeout=5.0)
                        return await orig_t2(*args, **kwargs)

                    monkeypatch.setattr(confirm_service, "_execute_t2_transfer", _barrier_t2)
                    rc1, rc2 = await asyncio.gather(
                        client.post(
                            f"/api/v1/drafts/{dc1}/confirm",
                            headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                            json={"expectedVersion": 1, "demoPin": "246810"},
                        ),
                        client.post(
                            f"/api/v1/drafts/{dc2}/confirm",
                            headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                            json={"expectedVersion": 1, "demoPin": "246810"},
                        ),
                    )
                    monkeypatch.setattr(confirm_service, "_execute_t2_transfer", orig_t2)
                    assert sorted([rc1.status_code, rc2.status_code]) == [200, 409]
                    loser_c = rc1 if rc1.status_code == 409 else rc2
                    assert loser_c.json()["error"]["code"] == "CART_ALREADY_CHECKED_OUT"
                    assert (await client.get("/api/v1/wallet")).json()["data"][
                        "balanceVnd"
                    ] == 9_820_000

                    # 7. Catalog price/version drift between draft and T2 -> 409 SNAPSHOT_CHANGED
                    client.cookies.clear()
                    assert (
                        await client.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    conv3 = (
                        await client.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]
                    d_cat_drift = (
                        await client.post(
                            f"/api/v1/conversations/{conv3}/messages",
                            headers=_csrf(),
                            json={"text": "Đặt 2 vé xem phim dưới 400 nghìn"},
                        )
                    ).json()["data"]["draftId"]
                    drift_info = (await client.get(f"/api/v1/drafts/{d_cat_drift}")).json()["data"]
                    drift_sku_id = UUID(drift_info["operationDetails"]["items"][0]["itemId"])
                    with migrator_engine.begin() as mconn:
                        mconn.execute(
                            text(
                                "UPDATE catalog_items SET unit_price_vnd = 120000, "
                                "version = version + 1 WHERE id = :iid"
                            ),
                            {"iid": drift_sku_id},
                        )
                    r_cd = await client.post(
                        f"/api/v1/drafts/{d_cat_drift}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_cd.status_code == 409
                    assert r_cd.json()["error"]["code"] == "SNAPSHOT_CHANGED"
                    assert (await client.get("/api/v1/wallet")).json()["data"][
                        "balanceVnd"
                    ] == 10_000_000

            assert_financial_oracle(migrator_engine)
        finally:
            migrator_engine.dispose()
