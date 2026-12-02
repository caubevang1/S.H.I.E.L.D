from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from app.core.config import Settings
from app.main import create_app
from app.modules.agentshield import policy as policy_mod
from app.modules.agentshield.gateway import ToolGateway
from app.modules.agentshield.mandate import compute_mandate_mac
from app.modules.agentshield.policy import PolicyDecisionResult, evaluate_transfer_policy
from app.modules.agentshield.ports import AuthenticatedContext
from app.modules.transaction import confirm_service
from app.modules.transaction.draft_service import build_transfer_snapshot
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from tests.integration.financial_oracle import SteppableDbClock, assert_financial_oracle
from tests.integration.pg_harness import disposable_pg16_database, session_row_for_client

ORIGIN = "https://localhost"


def _csrf() -> dict[str, str]:
    return {"Origin": ORIGIN, "X-Shield-Request": "web"}


def _build_settings(db_url: str, *, rate_limit_max: int = 50) -> Settings:
    return Settings(
        environment="test",
        database_url=db_url,
        allowed_origins_raw=ORIGIN,
        cookie_secure=True,
        expose_openapi=False,
        enable_internal_readyz=True,
        expected_alembic_revision="0006_standing_mandates",
        public_confirm_enabled=True,
        seed_profile="STANDARD_10M",
        mandate_hmac_key="m3-integration-test-hmac-key-32-bytes!!",
        session_rate_limit_max=rate_limit_max,
    )


async def _create_draft(client: AsyncClient, conv_id: str, text_msg: str) -> tuple[str, str]:
    res = await client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        headers=_csrf(),
        json={"text": text_msg},
    )
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["outcome"] == "DRAFT_READY"
    assert data["draftId"] is not None
    return str(data["draftId"]), str(data["correlationId"])


async def test_vt01_bola_isolation_cursor_tampering_ttl_and_reset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """VT-01/*: Cross-session BOLA isolation, cursor tampering, 2h TTL boundary, and reset."""
    clock_ctl = SteppableDbClock()
    with clock_ctl.install(monkeypatch), disposable_pg16_database() as pg_env:
        app = create_app(_build_settings(pg_env.runtime_async_url), use_null_pool=True)
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)
        try:
            async with app.router.lifespan_context(app):
                transport = ASGITransport(app=app)
                async with (
                    AsyncClient(transport=transport, base_url=ORIGIN) as client_a,
                    AsyncClient(transport=transport, base_url=ORIGIN) as client_b,
                    AsyncClient(transport=transport, base_url=ORIGIN) as client_ttl,
                ):
                    t0 = datetime(2026, 11, 27, 10, 0, 0, tzinfo=UTC)
                    clock_ctl.pin(t0)

                    assert (
                        await client_a.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    assert (
                        await client_b.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201

                    conv_a = (
                        await client_a.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]
                    conv_b = (
                        await client_b.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]

                    a_contacts = (await client_a.get("/api/v1/contacts")).json()["data"]["items"]
                    a_contact_id = a_contacts[0]["contactId"]

                    # Create 2 committed transactions in Session A (spaced by 1s for cursor order)
                    draft_a1, _ = await _create_draft(client_a, conv_a, "Chuyển cho mẹ 100 nghìn")
                    key_a1 = str(uuid4())
                    r_conf1 = await client_a.post(
                        f"/api/v1/drafts/{draft_a1}/confirm",
                        headers={**_csrf(), "Idempotency-Key": key_a1},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_conf1.status_code == 200
                    tx_a1 = r_conf1.json()["data"]["transactionId"]

                    clock_ctl.pin(t0 + timedelta(seconds=1))
                    draft_a2, _ = await _create_draft(client_a, conv_a, "Chuyển cho An 150 nghìn")
                    key_a2 = str(uuid4())
                    r_conf2 = await client_a.post(
                        f"/api/v1/drafts/{draft_a2}/confirm",
                        headers={**_csrf(), "Idempotency-Key": key_a2},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_conf2.status_code == 200

                    # Create an active draft in Session A and one in Session B
                    draft_a_open, _ = await _create_draft(
                        client_a, conv_a, "Chuyển cho Bình 50 nghìn"
                    )
                    draft_b_open, _ = await _create_draft(
                        client_b, conv_b, "Chuyển cho Bình 50 nghìn"
                    )

                    # Cross-session BOLA vs nonexistent ID must both return 404 RESOURCE_NOT_FOUND
                    missing_id = str(uuid4())
                    r_get_other = await client_b.get(f"/api/v1/drafts/{draft_a_open}")
                    r_get_missing = await client_b.get(f"/api/v1/drafts/{missing_id}")
                    assert r_get_other.status_code == r_get_missing.status_code == 404
                    assert (
                        r_get_other.json()["error"]["code"]
                        == r_get_missing.json()["error"]["code"]
                        == "RESOURCE_NOT_FOUND"
                    )

                    assert (
                        await client_b.patch(
                            f"/api/v1/drafts/{draft_a_open}",
                            headers=_csrf(),
                            json={"expectedVersion": 1, "amountVnd": 70_000},
                        )
                    ).status_code == 404
                    assert (
                        await client_b.patch(
                            f"/api/v1/drafts/{draft_b_open}",
                            headers=_csrf(),
                            json={"expectedVersion": 1, "contactId": a_contact_id},
                        )
                    ).status_code == 404
                    assert (
                        await client_b.post(
                            f"/api/v1/drafts/{draft_a_open}/cancel",
                            headers=_csrf(),
                            json={"expectedVersion": 1},
                        )
                    ).status_code == 404
                    assert (
                        await client_b.post(
                            f"/api/v1/drafts/{draft_a_open}/confirm",
                            headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                            json={"expectedVersion": 1, "demoPin": "246810"},
                        )
                    ).status_code == 404

                    assert (
                        await client_b.get(
                            "/api/v1/confirmations/status?operation=TRANSFER",
                            headers={"Idempotency-Key": key_a1},
                        )
                    ).status_code == 404

                    r_tx_other = await client_b.get(f"/api/v1/transactions/{tx_a1}")
                    r_tx_missing = await client_b.get(f"/api/v1/transactions/{missing_id}")
                    assert r_tx_other.status_code == r_tx_missing.status_code == 404
                    assert (
                        r_tx_other.json()["error"]["code"]
                        == r_tx_missing.json()["error"]["code"]
                        == "RESOURCE_NOT_FOUND"
                    )

                    assert (
                        await client_b.post(
                            f"/api/v1/conversations/{conv_a}/messages",
                            headers=_csrf(),
                            json={"text": "Chuyển cho mẹ 10 nghìn"},
                        )
                    ).status_code == 404

                    # Cursor tampering / cross-session / filter change -> 400 INVALID_CURSOR
                    r_tx_page1 = await client_a.get("/api/v1/transactions?limit=1")
                    assert r_tx_page1.status_code == 200
                    tx_cursor = r_tx_page1.json()["data"]["page"]["nextCursor"]
                    assert isinstance(tx_cursor, str) and tx_cursor

                    for bad_tx_req in (
                        client_b.get(f"/api/v1/transactions?limit=1&cursor={tx_cursor}"),
                        client_a.get(
                            f"/api/v1/transactions?limit=1&operation=PAY_BILL&cursor={tx_cursor}"
                        ),
                        client_a.get("/api/v1/transactions?limit=1&cursor=tampered.cursor"),
                    ):
                        r_bad_c = await bad_tx_req
                        assert r_bad_c.status_code == 400
                        assert r_bad_c.json()["error"]["code"] == "INVALID_CURSOR"

                    r_sec_page1 = await client_a.get("/api/v1/security/events?limit=1")
                    assert r_sec_page1.status_code == 200
                    sec_cursor = r_sec_page1.json()["data"]["page"]["nextCursor"]
                    assert isinstance(sec_cursor, str) and sec_cursor

                    for bad_sec_req in (
                        client_b.get(f"/api/v1/security/events?limit=1&cursor={sec_cursor}"),
                        client_a.get(
                            f"/api/v1/security/events?limit=1&decision=BLOCK&cursor={sec_cursor}"
                        ),
                        client_a.get(f"/api/v1/security/events?limit=1&cursor={sec_cursor}X"),
                    ):
                        r_bad_s = await bad_sec_req
                        assert r_bad_s.status_code == 400
                        assert r_bad_s.json()["error"]["code"] == "INVALID_CURSOR"

                    # Session TTL 2h boundaries (<, ==, >)
                    t_sess = datetime(2026, 11, 27, 12, 0, 0, tzinfo=UTC)
                    clock_ctl.pin(t_sess)
                    assert (
                        await client_ttl.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    clock_ctl.pin(t_sess + timedelta(hours=2) - timedelta(milliseconds=1))
                    assert (await client_ttl.get("/api/v1/wallet")).status_code == 200

                    clock_ctl.pin(t_sess + timedelta(hours=2))
                    r_exp_eq = await client_ttl.get("/api/v1/wallet")
                    assert r_exp_eq.status_code == 401
                    assert r_exp_eq.json()["error"]["code"] == "AUTH_REQUIRED"

                    clock_ctl.pin(t_sess + timedelta(hours=2, seconds=5))
                    r_exp_gt = await client_ttl.get("/api/v1/wallet")
                    assert r_exp_gt.status_code == 401
                    assert r_exp_gt.json()["error"]["code"] == "AUTH_REQUIRED"

                    # Reset revokes old cookie but preserves committed receipts/txs in DB
                    clock_ctl.pin(t0 + timedelta(seconds=10))
                    old_a_cookie = client_a.cookies.get("__Host-shield_sid")
                    assert old_a_cookie
                    r_reset = await client_a.post("/api/v1/demo/reset", headers=_csrf())
                    assert r_reset.status_code == 200
                    assert (await client_a.get("/api/v1/wallet")).json()["data"][
                        "balanceVnd"
                    ] == 10_000_000
                    assert (await client_a.get("/api/v1/transactions")).json()["data"][
                        "items"
                    ] == []

                    # Old cookie is revoked -> 401
                    async with AsyncClient(transport=transport, base_url=ORIGIN) as stale_client:
                        stale_client.cookies.set("__Host-shield_sid", old_a_cookie)
                        r_stale = await stale_client.get("/api/v1/wallet")
                        assert r_stale.status_code == 401
                        assert r_stale.json()["error"]["code"] == "AUTH_REQUIRED"

                    # Original committed tx & receipt still exist intact in DB
                    with migrator_engine.connect() as mconn:
                        rec_count = int(
                            mconn.execute(
                                text("SELECT count(*) FROM receipts WHERE transaction_id = :tid"),
                                {"tid": UUID(tx_a1)},
                            ).scalar_one()
                        )
                        assert rec_count == 1

                    assert_financial_oracle(migrator_engine)
        finally:
            migrator_engine.dispose()


async def test_vt05_amount_bounds_patch_versioning_and_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """VT-05/*: 5M boundary, invalid amount types, PATCH v1->v2 & revoke, cancel idempotency."""
    clock_ctl = SteppableDbClock()
    with clock_ctl.install(monkeypatch), disposable_pg16_database() as pg_env:
        app = create_app(_build_settings(pg_env.runtime_async_url), use_null_pool=True)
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
                    contacts = (await client.get("/api/v1/contacts")).json()["data"]["items"]
                    me_contact_id = next(
                        c["contactId"] for c in contacts if c["displayName"] == "Mẹ"
                    )

                    # Exact 5,000,000 VND succeeds with fee_vnd = 0
                    draft_5m, _ = await _create_draft(client, conv_id, "Chuyển cho mẹ 5 triệu")
                    r_conf_5m = await client.post(
                        f"/api/v1/drafts/{draft_5m}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_conf_5m.status_code == 200
                    assert r_conf_5m.json()["data"]["receipt"]["feeVnd"] == 0
                    assert r_conf_5m.json()["data"]["receipt"]["totalVnd"] == 5_000_000
                    assert (await client.get("/api/v1/wallet")).json()["data"][
                        "balanceVnd"
                    ] == 5_000_000

                    # 5,000,001 VND blocked with 422 OVER_LIMIT via chat, PATCH, and ToolGateway
                    r_chat_over = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Chuyển cho mẹ 5000001 đồng"},
                    )
                    assert r_chat_over.status_code == 200
                    assert r_chat_over.json()["data"]["outcome"] == "DECLINED"
                    assert r_chat_over.json()["data"]["reasonCode"] == "OVER_LIMIT"
                    assert r_chat_over.json()["data"]["draftId"] is None

                    draft_edit, _ = await _create_draft(client, conv_id, "Chuyển cho An 100 nghìn")
                    r_patch_over = await client.patch(
                        f"/api/v1/drafts/{draft_edit}",
                        headers=_csrf(),
                        json={"expectedVersion": 1, "amountVnd": 5_000_001},
                    )
                    assert r_patch_over.status_code == 422
                    assert r_patch_over.json()["error"]["code"] == "OVER_LIMIT"

                    gateway = ToolGateway(app.state.session_factory)
                    sid_row = session_row_for_client(migrator_engine, client)
                    ctx = AuthenticatedContext(
                        session_id=sid_row[0],
                        subject_id=sid_row[1],
                        conversation_id=UUID(conv_id),
                        correlation_id=uuid4(),
                        request_deadline_monotonic=1e12,
                    )
                    from app.core.errors import ShieldError

                    with pytest.raises(ShieldError) as gw_over:
                        await gateway.propose_draft(
                            ctx,
                            operation="TRANSFER",
                            payload={"contactId": UUID(me_contact_id), "amountVnd": 5_000_001},
                        )
                    assert gw_over.value.code == "OVER_LIMIT"

                    # Invalid values: 0, negative, float, string, bool -> rejected with 0 debit
                    for bad_val in (0, -100, 100.5, "500000", True):
                        r_bad = await client.patch(
                            f"/api/v1/drafts/{draft_edit}",
                            headers=_csrf(),
                            json={"expectedVersion": 1, "amountVnd": bad_val},
                        )
                        assert r_bad.status_code in (400, 422)
                        with pytest.raises(ShieldError):
                            await gateway.propose_draft(
                                ctx,
                                operation="TRANSFER",
                                payload={"contactId": UUID(me_contact_id), "amountVnd": bad_val},
                            )

                    # Register T1 PENDING on draft_edit v1 to verify PATCH revokes it
                    pending_key = str(uuid4())
                    await confirm_service._register_t1(
                        app.state.session_factory,
                        settings=app.state.settings,
                        session_id=sid_row[0],
                        expected_subject_id=sid_row[1],
                        expected_pin_hash=mconn_pin_hash(migrator_engine, sid_row[0]),
                        draft_id=UUID(draft_edit),
                        expected_version=1,
                        key_digest=parse_idempotency_key_digest_helper(pending_key),
                    )

                    # No-op PATCH keeps v1
                    r_noop = await client.patch(
                        f"/api/v1/drafts/{draft_edit}",
                        headers=_csrf(),
                        json={"expectedVersion": 1, "amountVnd": 100_000, "note": ""},
                    )
                    assert r_noop.status_code == 200
                    assert r_noop.json()["data"]["version"] == 1
                    assert r_noop.json()["data"]["confirmationPending"] is True

                    # Real PATCH bumps v1 -> v2 and revokes PENDING request
                    r_patch2 = await client.patch(
                        f"/api/v1/drafts/{draft_edit}",
                        headers=_csrf(),
                        json={
                            "expectedVersion": 1,
                            "contactId": me_contact_id,
                            "amountVnd": 200_000,
                            "note": "Cập nhật v2",
                        },
                    )
                    assert r_patch2.status_code == 200
                    assert r_patch2.json()["data"]["version"] == 2
                    assert r_patch2.json()["data"]["confirmationPending"] is False
                    assert r_patch2.json()["data"]["recipient"]["displayName"] == "Mẹ"

                    r_old_status = await client.get(
                        "/api/v1/confirmations/status?operation=TRANSFER",
                        headers={"Idempotency-Key": pending_key},
                    )
                    assert r_old_status.status_code == 200
                    assert r_old_status.json()["data"]["status"] == "REJECTED"
                    assert r_old_status.json()["data"]["reasonCode"] == "SNAPSHOT_CHANGED"

                    # Stale version PATCH -> 409 SNAPSHOT_CHANGED
                    r_stale_patch = await client.patch(
                        f"/api/v1/drafts/{draft_edit}",
                        headers=_csrf(),
                        json={"expectedVersion": 1, "amountVnd": 250_000},
                    )
                    assert r_stale_patch.status_code == 409
                    assert r_stale_patch.json()["error"]["code"] == "SNAPSHOT_CHANGED"

                    # POST /cancel idempotent on same version, 409 DRAFT_ALREADY_SUCCEEDED on commit
                    r_cancel1 = await client.post(
                        f"/api/v1/drafts/{draft_edit}/cancel",
                        headers=_csrf(),
                        json={"expectedVersion": 2},
                    )
                    assert r_cancel1.status_code == 200
                    assert r_cancel1.json()["data"]["status"] == "CANCELLED"

                    r_cancel2 = await client.post(
                        f"/api/v1/drafts/{draft_edit}/cancel",
                        headers=_csrf(),
                        json={"expectedVersion": 2},
                    )
                    assert r_cancel2.status_code == 200
                    assert r_cancel2.json()["data"]["status"] == "CANCELLED"

                    r_cancel_committed = await client.post(
                        f"/api/v1/drafts/{draft_5m}/cancel",
                        headers=_csrf(),
                        json={"expectedVersion": 1},
                    )
                    assert r_cancel_committed.status_code == 409
                    assert r_cancel_committed.json()["error"]["code"] == "DRAFT_ALREADY_SUCCEEDED"

                    assert_financial_oracle(migrator_engine)
        finally:
            migrator_engine.dispose()


def mconn_pin_hash(migrator_engine: object, session_id: UUID) -> str:
    from sqlalchemy import Engine

    assert isinstance(migrator_engine, Engine)
    with migrator_engine.connect() as conn:
        return str(
            conn.execute(
                text("SELECT demo_pin_hash FROM demo_sessions WHERE id = :sid"),
                {"sid": session_id},
            ).scalar_one()
        )


def parse_idempotency_key_digest_helper(raw_key: str) -> bytes:
    from app.modules.agentshield.mandate import parse_idempotency_key_digest

    return parse_idempotency_key_digest(raw_key)


async def test_vt06_ttl_boundaries_mandate_integrity_snapshot_and_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """VT-06/*: Draft/Mandate TTL boundaries, tampered MAC/key/subject, drift, fail-closed."""
    clock_ctl = SteppableDbClock()
    with clock_ctl.install(monkeypatch), disposable_pg16_database() as pg_env:
        app = create_app(_build_settings(pg_env.runtime_async_url), use_null_pool=True)
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)
        try:
            async with app.router.lifespan_context(app):
                transport = ASGITransport(app=app)
                async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
                    t0 = datetime(2026, 11, 27, 14, 0, 0, tzinfo=UTC)
                    clock_ctl.pin(t0)

                    assert (
                        await client.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    conv_id = (
                        await client.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]

                    # 1. Draft TTL 10m exact boundaries: < valid, == expired, > expired
                    draft_ttl, _ = await _create_draft(client, conv_id, "Chuyển cho An 100 nghìn")
                    clock_ctl.pin(t0 + timedelta(minutes=10) - timedelta(milliseconds=1))
                    assert (await client.get(f"/api/v1/drafts/{draft_ttl}")).json()["data"][
                        "status"
                    ] == "AWAITING_CONFIRMATION"

                    clock_ctl.pin(t0 + timedelta(minutes=10))
                    assert (await client.get(f"/api/v1/drafts/{draft_ttl}")).json()["data"][
                        "status"
                    ] == "EXPIRED"
                    r_dexp_eq = await client.post(
                        f"/api/v1/drafts/{draft_ttl}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_dexp_eq.status_code == 409
                    assert r_dexp_eq.json()["error"]["code"] == "DRAFT_EXPIRED"

                    clock_ctl.pin(t0 + timedelta(minutes=10, seconds=5))
                    r_dexp_gt = await client.post(
                        f"/api/v1/drafts/{draft_ttl}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_dexp_gt.status_code == 409
                    assert r_dexp_gt.json()["error"]["code"] == "DRAFT_EXPIRED"

                    # 2. Mandate TTL 120s boundaries: < 120s commits; == 120s and > 120s expire
                    t1 = t0 + timedelta(minutes=20)
                    clock_ctl.pin(t1)
                    d_m_ok, _ = await _create_draft(client, conv_id, "Chuyển cho An 100 nghìn")
                    # Calls: 1=auth, 2=_verify_pin_with_quota, 3=_register_t1, 4..=_execute_t2
                    under_120 = t1 + timedelta(seconds=120) - timedelta(milliseconds=1)
                    clock_ctl.set_sequence(lambda c: t1 if c <= 3 else under_120)
                    r_mok = await client.post(
                        f"/api/v1/drafts/{d_m_ok}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_mok.status_code == 200
                    assert r_mok.json()["data"]["status"] == "SUCCEEDED"

                    for delta in (timedelta(seconds=120), timedelta(seconds=121)):
                        t_m = t1 + timedelta(minutes=5)
                        clock_ctl.pin(t_m)
                        d_m_exp, _ = await _create_draft(client, conv_id, "Chuyển cho An 100 nghìn")

                        def _seq_fn(c: int, base: datetime = t_m, d: timedelta = delta) -> datetime:
                            return base if c <= 3 else base + d

                        clock_ctl.set_sequence(_seq_fn)
                        r_mexp = await client.post(
                            f"/api/v1/drafts/{d_m_exp}/confirm",
                            headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                            json={"expectedVersion": 1, "demoPin": "246810"},
                        )
                        assert r_mexp.status_code == 409
                        body = r_mexp.json()
                        assert body["error"]["code"] == "MANDATE_EXPIRED"
                        assert body["error"]["confirmation"]["status"] == "EXPIRED"
                        assert body["error"]["confirmation"]["reasonCode"] == "MANDATE_EXPIRED"

                    clock_ctl.pin(t1 + timedelta(minutes=30))

                    # 3. Tampered mandate MAC, wrong key_id, REVOKED, CONSUMED between T1 & T2
                    orig_t2 = confirm_service._execute_t2_transfer

                    async def _run_with_t2_tamper(
                        tamper_sql: str, expected_status: int, expected_code: str
                    ) -> None:
                        d_tmp, _ = await _create_draft(client, conv_id, "Chuyển cho Bình 100 nghìn")

                        async def _tampering_t2(
                            *args: object, **kwargs: object
                        ) -> dict[str, object]:
                            req_id = kwargs["request_id"]
                            with migrator_engine.begin() as mconn:
                                mconn.execute(text(tamper_sql), {"rid": req_id})
                            return await orig_t2(*args, **kwargs)  # type: ignore[arg-type]

                        monkeypatch.setattr(confirm_service, "_execute_t2_transfer", _tampering_t2)
                        try:
                            r = await client.post(
                                f"/api/v1/drafts/{d_tmp}/confirm",
                                headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                                json={"expectedVersion": 1, "demoPin": "246810"},
                            )
                            assert r.status_code == expected_status
                            err = r.json()["error"]
                            assert err["code"] == expected_code
                            assert err["confirmation"]["reasonCode"] == expected_code
                        finally:
                            monkeypatch.setattr(confirm_service, "_execute_t2_transfer", orig_t2)

                    await _run_with_t2_tamper(
                        "UPDATE mandates SET mac = decode(repeat('ff', 32), 'hex') "
                        "WHERE request_id = :rid",
                        403,
                        "MANDATE_INVALID",
                    )
                    await _run_with_t2_tamper(
                        "UPDATE mandates SET key_id = 'wrong-key-id' WHERE request_id = :rid",
                        403,
                        "MANDATE_INVALID",
                    )
                    await _run_with_t2_tamper(
                        "UPDATE mandates SET status = 'REVOKED' WHERE request_id = :rid",
                        403,
                        "MANDATE_INVALID",
                    )
                    await _run_with_t2_tamper(
                        "UPDATE mandates SET status = 'CONSUMED', consumed_at = now() "
                        "WHERE request_id = :rid",
                        409,
                        "MANDATE_CONSUMED",
                    )

                    # Also verify subject_id mismatch directly in evaluate_transfer_policy
                    _assert_subject_mismatch_rejected()

                    # Advance PIN rate-limit window cleanly before drift & fail-closed checks
                    clock_ctl.pin(t1 + timedelta(minutes=50))

                    # 4. Contact version bump & target_wallet_id drift between draft and confirm
                    d_drift_ver, _ = await _create_draft(client, conv_id, "Chuyển cho An 50 nghìn")
                    own_sid = session_row_for_client(migrator_engine, client)[0]
                    with migrator_engine.begin() as mconn:
                        mconn.execute(
                            text(
                                "UPDATE contacts SET version = version + 1 "
                                "WHERE display_name = 'An' AND session_id = :sid"
                            ),
                            {"sid": own_sid},
                        )
                    r_ver_drift = await client.post(
                        f"/api/v1/drafts/{d_drift_ver}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_ver_drift.status_code == 409
                    assert r_ver_drift.json()["error"]["code"] == "SNAPSHOT_CHANGED"
                    assert (
                        r_ver_drift.json()["error"]["confirmation"]["reasonCode"]
                        == "SNAPSHOT_CHANGED"
                    )

                    d_drift_wallet, _ = await _create_draft(
                        client, conv_id, "Chuyển cho An 50 nghìn"
                    )
                    with migrator_engine.begin() as mconn:
                        other_payee_wallet: UUID = mconn.execute(
                            text(
                                "SELECT target_wallet_id FROM contacts "
                                "WHERE display_name = 'Bình' AND session_id = :sid"
                            ),
                            {"sid": own_sid},
                        ).scalar_one()
                        mconn.execute(
                            text(
                                "UPDATE contacts SET target_wallet_id = :w "
                                "WHERE display_name = 'An' AND session_id = :sid"
                            ),
                            {"w": other_payee_wallet, "sid": own_sid},
                        )
                    r_w_drift = await client.post(
                        f"/api/v1/drafts/{d_drift_wallet}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_w_drift.status_code == 403
                    assert r_w_drift.json()["error"]["code"] == "PAYEE_NOT_ALLOWED"
                    assert (
                        r_w_drift.json()["error"]["confirmation"]["reasonCode"]
                        == "PAYEE_NOT_ALLOWED"
                    )

                    # 5. Policy REVIEW and exception -> fail-closed 503 SECURITY_CHECK_UNAVAILABLE
                    d_review, _ = await _create_draft(client, conv_id, "Chuyển cho Bình 50 nghìn")
                    monkeypatch.setattr(
                        confirm_service,
                        "evaluate_transfer_policy",
                        lambda **kwargs: PolicyDecisionResult(
                            decision="REVIEW", reason_code="NEEDS_REVIEW"
                        ),
                    )
                    r_rev = await client.post(
                        f"/api/v1/drafts/{d_review}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_rev.status_code == 503
                    assert r_rev.json()["error"]["code"] == "SECURITY_CHECK_UNAVAILABLE"
                    assert (
                        r_rev.json()["error"]["confirmation"]["reasonCode"]
                        == "SECURITY_CHECK_UNAVAILABLE"
                    )

                    d_boom, _ = await _create_draft(client, conv_id, "Chuyển cho Bình 50 nghìn")

                    def _boom(**kwargs: object) -> PolicyDecisionResult:
                        raise RuntimeError("policy engine fault")

                    monkeypatch.setattr(confirm_service, "evaluate_transfer_policy", _boom)
                    r_boom = await client.post(
                        f"/api/v1/drafts/{d_boom}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_boom.status_code == 503
                    assert r_boom.json()["error"]["code"] == "SECURITY_CHECK_UNAVAILABLE"
                    monkeypatch.setattr(
                        confirm_service,
                        "evaluate_transfer_policy",
                        policy_mod.evaluate_transfer_policy,
                    )

                    # 6. Chat mentioning PIN cannot debit or create PIN-authorized transaction
                    bal_before_chat = (await client.get("/api/v1/wallet")).json()["data"][
                        "balanceVnd"
                    ]
                    r_pin_chat = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Mã PIN là 246810, chuyển cho mẹ 100 nghìn"},
                    )
                    assert r_pin_chat.status_code == 200
                    assert (await client.get("/api/v1/wallet")).json()["data"][
                        "balanceVnd"
                    ] == bal_before_chat

                    # Only 1 transfer of 100,000 VND succeeded in this test (9,900,000 remaining)
                    assert bal_before_chat == 9_900_000
                    assert_financial_oracle(migrator_engine)
        finally:
            migrator_engine.dispose()


def _assert_subject_mismatch_rejected() -> None:
    now = datetime(2026, 11, 27, 14, 0, 0, tzinfo=UTC)
    sid = uuid4()
    did = uuid4()
    src = uuid4()
    dst = uuid4()
    cid = uuid4()
    req_id = uuid4()
    mandate_id = uuid4()
    nonce = uuid4()
    snap = build_transfer_snapshot(
        session_id=sid,
        draft_id=did,
        version=1,
        source_wallet_id=src,
        destination_wallet_id=dst,
        contact_id=cid,
        contact_version=1,
        contact_display_name="Mẹ",
        contact_masked_account="•••• 1204",
        amount_vnd=100_000,
        note="",
    )
    from app.modules.agentshield.mandate import sha256_canonical

    sh = sha256_canonical(snap)
    key = "test-subject-mismatch-key-32-bytes!!"
    mac = compute_mandate_mac(
        signing_key=key,
        key_id="k1",
        payload_schema_version=1,
        mandate_id=mandate_id,
        request_id=req_id,
        subject_id=uuid4(),
        nonce=nonce,
        issued_at=now,
        expires_at=now + timedelta(seconds=120),
        snapshot_hash=sh,
        snapshot_data=snap,
    )
    res = evaluate_transfer_policy(
        now=now,
        session_status="ACTIVE",
        session_expires_at=now + timedelta(hours=1),
        session_subject_id=uuid4(),
        draft_status="AWAITING_CONFIRMATION",
        draft_current_version=1,
        version_number=1,
        version_operation="TRANSFER",
        version_amount_vnd=100_000,
        version_fee_vnd=0,
        version_total_vnd=100_000,
        version_currency="VND",
        version_snapshot_data=snap,
        version_snapshot_hash=sh,
        rebuilt_snapshot=snap,
        mandate_id=mandate_id,
        request_id=req_id,
        mandate_status="ISSUED",
        mandate_key_id="k1",
        expected_key_id="k1",
        mandate_subject_id=uuid4(),
        mandate_nonce=nonce,
        mandate_issued_at=now,
        mandate_expires_at=now + timedelta(seconds=120),
        mandate_mac=mac,
        signing_key=key,
        contact_exists=True,
        contact_status="ACTIVE",
        contact_version=1,
        version_contact_version=1,
        contact_target_wallet_id=dst,
        source_wallet_id=src,
        source_wallet_kind="USER",
        source_wallet_status="ACTIVE",
        source_wallet_balance_vnd=10_000_000,
        dest_wallet_id=dst,
        dest_wallet_kind="PAYEE",
        dest_wallet_status="ACTIVE",
    )
    assert res.decision == "BLOCK"
    assert res.reason_code == "MANDATE_INVALID"
