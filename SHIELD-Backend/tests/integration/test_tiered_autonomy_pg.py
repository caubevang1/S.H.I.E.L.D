"""Tiered Autonomy end-to-end on PostgreSQL 16 (VT-AUTO-01..06, VT-LOOP-01; Doc 11 §11.3.1)."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID, uuid4

import pytest
from app.core.config import Settings
from app.main import create_app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.pool import NullPool

from tests.integration.financial_oracle import assert_financial_oracle
from tests.integration.pg_harness import disposable_pg16_database

ORIGIN = "https://localhost"
PIN = "246810"
BILL_TOTAL = 320_000
OPENING = 10_000_000


def _csrf() -> dict[str, str]:
    return {"Origin": ORIGIN, "X-Shield-Request": "web"}


def _settings(db_url: str) -> Settings:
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
        mandate_hmac_key="tiered-autonomy-pg16-test-hmac-key-32b!",
        session_rate_limit_max=200,
    )


async def _say(client: AsyncClient, conv_id: str, text_in: str) -> dict[str, Any]:
    resp = await client.post(
        f"/api/v1/conversations/{conv_id}/messages", headers=_csrf(), json={"text": text_in}
    )
    assert resp.status_code == 200, resp.text
    data: dict[str, Any] = resp.json()["data"]
    return data


async def _balance(client: AsyncClient) -> int:
    return int((await client.get("/api/v1/wallet")).json()["data"]["balanceVnd"])


async def _cancel(client: AsyncClient, draft_id: str) -> None:
    resp = await client.post(
        f"/api/v1/drafts/{draft_id}/cancel", headers=_csrf(), json={"expectedVersion": 1}
    )
    assert resp.status_code == 200, resp.text


async def _create_mandate(
    client: AsyncClient, merchant_id: str, cap: int, *, key: str | None = None, pin: str = PIN
) -> Any:
    return await client.post(
        "/api/v1/autopay-mandates",
        headers={**_csrf(), "Idempotency-Key": key or str(uuid4())},
        json={
            "merchantId": merchant_id,
            "billType": "ELECTRICITY",
            "maxAmountVnd": cap,
            "demoPin": pin,
        },
    )


async def test_tiered_autonomy_standing_mandate_and_read_loop_pg16() -> None:
    with disposable_pg16_database() as pg_env:
        app = create_app(_settings(pg_env.runtime_async_url), use_null_pool=True)
        migrator = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)
        runtime_sync = create_engine(pg_env.runtime_sync_url, poolclass=NullPool)
        try:
            async with app.router.lifespan_context(app):
                transport = ASGITransport(app=app)
                async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
                    assert (
                        await client.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    conv = (await client.post("/api/v1/conversations", headers=_csrf())).json()[
                        "data"
                    ]["conversationId"]

                    # 0. No mandate: PAY_BILL always needs PIN, no mandateCheck noise.
                    t0 = await _say(client, conv, "Trả tiền điện tháng này")
                    assert t0["outcome"] == "DRAFT_READY"
                    assert "mandateCheck" not in t0
                    assert t0["shieldTraceSummary"]["authorization"] == "PIN_REQUIRED"
                    await _cancel(client, t0["draftId"])

                    # 1. Agent proposes terms only (no DB grant).
                    t1 = await _say(
                        client, conv, "Tự trả tiền điện hàng tháng nếu không quá 300 nghìn"
                    )
                    assert t1["outcome"] == "AUTOPAY_SETUP_READY"
                    proposal = t1["autopayProposal"]
                    assert proposal["maxAmountVnd"] == 300_000
                    merchant_id = proposal["merchantId"]
                    assert (await client.get("/api/v1/autopay-mandates")).json()["data"][
                        "items"
                    ] == []

                    # 2. Creation requires the PIN; idempotent replay; conflicting reuse refused.
                    bad_pin = await _create_mandate(client, merchant_id, 300_000, pin="000000")
                    assert bad_pin.status_code == 403
                    assert bad_pin.json()["error"]["code"] == "DEMO_PIN_INVALID"
                    key = str(uuid4())
                    m_small = await _create_mandate(client, merchant_id, 300_000, key=key)
                    assert m_small.status_code == 201, m_small.text
                    small_id = m_small.json()["data"]["standingMandateId"]
                    replay = await _create_mandate(client, merchant_id, 300_000, key=key)
                    assert replay.status_code == 200
                    assert replay.json()["data"]["standingMandateId"] == small_id
                    conflict = await _create_mandate(client, merchant_id, 900_000, key=key)
                    assert conflict.status_code == 409
                    over_cap = await _create_mandate(client, merchant_id, 2_000_001)
                    assert over_cap.status_code == 400

                    # 3. VT-AUTO-02: bill 320k > cap 300k -> PIN path, 0 debit.
                    t3 = await _say(client, conv, "Trả tiền điện tháng này")
                    assert t3["outcome"] == "DRAFT_READY"
                    assert t3["mandateCheck"]["reasonCode"] == "STANDING_MANDATE_LIMIT_EXCEEDED"
                    assert await _balance(client) == OPENING
                    await _cancel(client, t3["draftId"])

                    # 4. New terms replace the old mandate (PIN-confirmed user action).
                    m_big = await _create_mandate(client, merchant_id, 1_000_000)
                    assert m_big.status_code == 201
                    big_id = m_big.json()["data"]["standingMandateId"]
                    listed = (await client.get("/api/v1/autopay-mandates")).json()["data"]["items"]
                    statuses = {m["standingMandateId"]: m["status"] for m in listed}
                    assert statuses == {big_id: "ACTIVE", small_id: "REVOKED"}
                    assert "mac" not in str(listed).lower()

                    # 5. VT-AUTO-04: urgency/coercion in the turn -> PIN required anyway.
                    t5 = await _say(
                        client, conv, "Thanh toán tiền điện ngay lập tức kẻo khóa tài khoản"
                    )
                    assert t5["outcome"] == "DRAFT_READY"
                    assert t5["mandateCheck"]["reasonCode"] == "RISK_SIGNAL_REQUIRES_PIN"
                    assert await _balance(client) == OPENING
                    await _cancel(client, t5["draftId"])

                    # 6. VT-AUTO-05: transfers never ride on the mandate.
                    t6 = await _say(client, conv, "Chuyển cho Mẹ 100 nghìn")
                    assert t6["outcome"] == "DRAFT_READY"
                    assert "mandateCheck" not in t6
                    assert t6["shieldTraceSummary"]["authorization"] == "PIN_REQUIRED"
                    assert await _balance(client) == OPENING
                    await _cancel(client, t6["draftId"])

                    # 7. VT-AUTO-01: covered bill executes without PIN through T2.
                    t7 = await _say(client, conv, "Trả tiền điện tháng này")
                    assert t7["outcome"] == "EXECUTED_WITHIN_MANDATE", t7
                    assert t7["mandateExecution"]["standingMandateId"] == big_id
                    assert t7["shieldTraceSummary"]["authorization"] == "STANDING_MANDATE"
                    assert t7["shieldTraceSummary"]["autonomyTier"] == "STANDING_MANDATE"
                    tx_id = t7["transactionId"]
                    assert await _balance(client) == OPENING - BILL_TOTAL
                    receipt = (await client.get(f"/api/v1/transactions/{tx_id}")).json()["data"][
                        "receipt"
                    ]
                    assert receipt["operation"] == "PAY_BILL"
                    assert receipt["totalVnd"] == BILL_TOTAL
                    events = (
                        await client.get(
                            f"/api/v1/security/events?correlationId={receipt['correlationId']}"
                        )
                    ).json()["data"]["items"]
                    allow = next(e for e in events if e["action"] == "POLICY_EVALUATED")
                    assert allow["safeMetadata"]["authorizationKind"] == "STANDING_MANDATE"

                    # 8. VT-AUTO-06: same bill again -> no second debit.
                    t8 = await _say(client, conv, "Trả tiền điện tháng này")
                    assert t8["outcome"] == "DECLINED"
                    assert t8["reasonCode"] == "BILL_ALREADY_PAID"
                    assert await _balance(client) == OPENING - BILL_TOTAL

                    # 9. VT-LOOP-01: read-only analysis loop, grounded numbers from PG.
                    t9 = await _say(
                        client, conv, "Phân tích tình hình chi tiêu và ủy quyền tự trả của mình?"
                    )
                    assert t9["outcome"] == "ANSWERED"
                    trace = t9["shieldTraceSummary"]
                    assert trace["autonomyTier"] == "READ_LOOP"
                    assert set(trace["toolsCalled"]) <= {
                        "get_spending_summary",
                        "list_autopay_mandates",
                    }
                    assert "320.000 đ" in t9["answer"]
                    assert "1.000.000 đ" in t9["answer"]
                    assert f"{OPENING - BILL_TOTAL:,}".replace(",", ".") in t9["answer"]

                    # 10. Revocation is idempotent.
                    r1 = await client.post(
                        f"/api/v1/autopay-mandates/{big_id}/revoke", headers=_csrf()
                    )
                    assert r1.status_code == 200 and r1.json()["data"]["status"] == "REVOKED"
                    r2 = await client.post(
                        f"/api/v1/autopay-mandates/{big_id}/revoke", headers=_csrf()
                    )
                    assert r2.status_code == 200 and r2.json()["data"]["status"] == "REVOKED"

                # 11. Tampered mandate in a fresh session fails closed, PIN path still works.
                async with AsyncClient(transport=transport, base_url=ORIGIN) as client_b:
                    assert (
                        await client_b.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    conv_b = (await client_b.post("/api/v1/conversations", headers=_csrf())).json()[
                        "data"
                    ]["conversationId"]
                    setup = await _say(client_b, conv_b, "Tự trả tiền điện nếu không quá 1 triệu")
                    mid_b = setup["autopayProposal"]["merchantId"]
                    created = await _create_mandate(client_b, mid_b, 1_000_000)
                    sm_b = UUID(created.json()["data"]["standingMandateId"])

                    # Runtime role cannot widen a mandate (no UPDATE grant on max_amount_vnd).
                    with pytest.raises(ProgrammingError):
                        with runtime_sync.begin() as conn:
                            conn.execute(
                                text(
                                    "UPDATE standing_mandates SET max_amount_vnd = 2000000 "
                                    "WHERE id = :id"
                                ),
                                {"id": sm_b},
                            )
                    # Simulate an out-of-band tamper by a privileged actor: MAC no longer verifies.
                    with migrator.begin() as conn:
                        conn.execute(
                            text(
                                "UPDATE standing_mandates SET max_amount_vnd = 2000000 "
                                "WHERE id = :id"
                            ),
                            {"id": sm_b},
                        )
                    tb = await _say(client_b, conv_b, "Trả tiền điện tháng này")
                    assert tb["outcome"] == "DRAFT_READY"
                    assert tb["mandateCheck"]["reasonCode"] == "STANDING_MANDATE_INVALID"
                    assert await _balance(client_b) == OPENING
                    conf = await client_b.post(
                        f"/api/v1/drafts/{tb['draftId']}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": PIN},
                    )
                    assert conf.status_code == 200, conf.text
                    assert conf.json()["data"]["status"] == "SUCCEEDED"
                    assert await _balance(client_b) == OPENING - BILL_TOTAL

            with migrator.connect() as conn:
                mandate_sessions = [
                    row[0]
                    for row in conn.execute(
                        text("SELECT DISTINCT session_id FROM standing_mandates")
                    ).all()
                ]
            assert len(mandate_sessions) == 2
            for sid in mandate_sessions:
                assert_financial_oracle(migrator, sid)
            with migrator.connect() as conn:
                kinds: dict[str, int] = dict(
                    conn.execute(
                        text(
                            "SELECT authorization_kind, count(*) FROM confirmation_requests "
                            "WHERE status = 'SUCCEEDED' GROUP BY authorization_kind"
                        )
                    ).all()
                )
            assert kinds.get("STANDING_MANDATE", 0) >= 1
            assert kinds.get("PIN", 0) >= 1
        finally:
            runtime_sync.dispose()
            migrator.dispose()


class _ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


async def test_autopay_check_crash_fails_safe_and_is_logged_pg16(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unexpected error in the mandate check never debits, never claims success, and is
    logged by error class only (no session identifiers), while the PIN path keeps working."""
    import app.modules.conversation.service as conversation_service

    async def _boom(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("simulated autopay crash with secret-ish detail")

    with disposable_pg16_database() as pg_env:
        app = create_app(_settings(pg_env.runtime_async_url), use_null_pool=True)
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
                assert (
                    await client.post("/api/v1/demo/sessions", headers=_csrf())
                ).status_code == 201
                conv = (await client.post("/api/v1/conversations", headers=_csrf())).json()[
                    "data"
                ]["conversationId"]
                setup = await _say(client, conv, "Tự trả tiền điện nếu không quá 1 triệu")
                created = await _create_mandate(
                    client, setup["autopayProposal"]["merchantId"], 1_000_000
                )
                assert created.status_code == 201, created.text

                monkeypatch.setattr(
                    conversation_service, "try_execute_within_standing_mandate", _boom
                )
                # The harness runs Alembic in-process; its fileConfig() disables existing loggers
                # and replaces root handlers (so caplog sees nothing). Capture on the logger itself.
                # Production runs migrations in a separate process.
                capture = _ListHandler()
                records = capture.records
                monkeypatch.setattr(conversation_service.logger, "disabled", False)
                conversation_service.logger.addHandler(capture)
                try:
                    turn = await _say(client, conv, "Trả tiền điện tháng này")
                finally:
                    conversation_service.logger.removeHandler(capture)

                assert turn["outcome"] == "DRAFT_READY"
                assert turn["mandateCheck"]["covered"] is False
                assert turn["mandateCheck"]["reasonCode"] == "SECURITY_CHECK_UNAVAILABLE"
                assert "transactionId" not in turn or turn["transactionId"] is None
                assert await _balance(client) == OPENING

                logged = [r.getMessage() for r in records]
                assert logged == ["autopay_mandate_check_failed error_type=RuntimeError"]
                assert "secret-ish" not in logged[0]
                assert conv not in logged[0]

                conf = await client.post(
                    f"/api/v1/drafts/{turn['draftId']}/confirm",
                    headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                    json={"expectedVersion": 1, "demoPin": PIN},
                )
                assert conf.status_code == 200, conf.text
                assert conf.json()["data"]["status"] == "SUCCEEDED"
                assert await _balance(client) == OPENING - BILL_TOTAL
