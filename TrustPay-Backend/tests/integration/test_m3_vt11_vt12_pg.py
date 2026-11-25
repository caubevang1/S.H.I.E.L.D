from __future__ import annotations

import logging
from uuid import UUID, uuid4

from app.core.config import Settings
from app.main import create_app
from app.modules.agent.providers.mock import MockLLMAdapter
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from tests.integration.financial_oracle import assert_financial_oracle
from tests.integration.pg_harness import disposable_pg16_database

ORIGIN = "https://localhost"


def _csrf() -> dict[str, str]:
    return {"Origin": ORIGIN, "X-TrustPay-Request": "web"}


class _ListLogHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


class _RecordingLLMAdapter:
    model_id = "mock-recording-v1"
    provider_name = "mock"

    def __init__(self) -> None:
        self._inner = MockLLMAdapter()
        self.calls: list[tuple[str, str]] = []

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_payload: str,
        json_schema: dict[str, object],
        max_output_tokens: int,
        timeout_seconds: float,
    ) -> str:
        self.calls.append((system_prompt, user_payload))
        return await self._inner.generate_structured(
            system_prompt=system_prompt,
            user_payload=user_payload,
            json_schema=json_schema,
            max_output_tokens=max_output_tokens,
            timeout_seconds=timeout_seconds,
        )


class _LockInspectingLLMAdapter:
    model_id = "mock-lock-check-v1"
    provider_name = "mock"

    def __init__(self, migrator_sync_url: str) -> None:
        self._inner = MockLLMAdapter()
        self._engine = create_engine(migrator_sync_url, poolclass=NullPool)
        self.inspected_count = 0
        self.violations: list[str] = []

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_payload: str,
        json_schema: dict[str, object],
        max_output_tokens: int,
        timeout_seconds: float,
    ) -> str:
        with self._engine.connect() as conn:
            in_tx = conn.execute(
                text(
                    """
                    SELECT pid, state, query
                      FROM pg_stat_activity
                     WHERE usename = 'trustpay_runtime'
                       AND state LIKE '%in transaction%'
                       AND pid <> pg_backend_pid()
                    """
                )
            ).all()
            if in_tx:
                self.violations.append(f"Open runtime transactions during LLM inference: {in_tx}")

            locks = conn.execute(
                text(
                    """
                    SELECT c.relname, l.mode
                      FROM pg_locks l
                      JOIN pg_stat_activity a ON a.pid = l.pid
                      LEFT JOIN pg_class c ON c.oid = l.relation
                     WHERE a.usename = 'trustpay_runtime'
                       AND l.mode IN (
                           'RowExclusiveLock',
                           'ShareUpdateExclusiveLock',
                           'ShareRowExclusiveLock',
                           'ExclusiveLock',
                           'AccessExclusiveLock'
                       )
                    """
                )
            ).all()
            if locks:
                self.violations.append(f"Write/row locks held during LLM inference: {locks}")

        self.inspected_count += 1
        return await self._inner.generate_structured(
            system_prompt=system_prompt,
            user_payload=user_payload,
            json_schema=json_schema,
            max_output_tokens=max_output_tokens,
            timeout_seconds=timeout_seconds,
        )

    def dispose(self) -> None:
        self._engine.dispose()


async def test_vt11_correlation_chain_and_zero_canary_leak() -> None:
    """VT-11/*: Full correlationId chains and zero secret/canary leak across DB/API/logs/LLM."""
    canary_pin = "918273"
    canary_hmac = "CANARY_HMAC_SECRET_KEY_32_BYTES!!"
    canary_note = "CANARY_NOTE_SECRET_1111"
    canary_bearer = "CANARY_BEARER_2222"
    canary_sid_text = "CANARY_SID_3333"

    log_handler = _ListLogHandler()
    http_logger = logging.getLogger("trustpay.http")
    http_logger.addHandler(log_handler)
    http_logger.setLevel(logging.INFO)

    with disposable_pg16_database() as pg_env:
        settings = Settings(
            environment="test",
            database_url=pg_env.runtime_async_url,
            allowed_origins_raw=ORIGIN,
            cookie_secure=True,
            expose_openapi=False,
            enable_internal_readyz=True,
            expected_alembic_revision="0005_daily_assistant_usage",
            public_confirm_enabled=True,
            seed_profile="STANDARD_10M",
            demo_pin=canary_pin,
            mandate_hmac_key=canary_hmac,
            session_rate_limit_max=50,
        )
        app = create_app(settings, use_null_pool=True)
        llm_recorder = _RecordingLLMAdapter()
        app.state.llm_adapter = llm_recorder
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)

        captured_bodies: list[str] = []
        used_keys: list[str] = []
        try:
            async with app.router.lifespan_context(app):
                transport = ASGITransport(app=app)
                async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
                    r_sess = await client.post("/api/v1/demo/sessions", headers=_csrf())
                    assert r_sess.status_code == 201
                    captured_bodies.append(r_sess.text)
                    session_cookie = client.cookies.get("__Host-trustpay_sid")
                    assert session_cookie

                    r_conv = await client.post("/api/v1/conversations", headers=_csrf())
                    assert r_conv.status_code == 201
                    conv_id = r_conv.json()["data"]["conversationId"]

                    # Flow 1: Committed transfer with embedded canaries + PIN label in user input
                    r_turn1 = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={
                            "text": (
                                f"Chuyển cho mẹ 5 triệu ghi chú {canary_note} "
                                f"PIN là {canary_pin} Bearer {canary_bearer}"
                            )
                        },
                    )
                    assert r_turn1.status_code == 200
                    captured_bodies.append(r_turn1.text)
                    corr_ok = r_turn1.json()["data"]["correlationId"]
                    draft_ok = r_turn1.json()["data"]["draftId"]

                    key_ok = str(uuid4())
                    used_keys.append(key_ok)
                    r_conf_ok = await client.post(
                        f"/api/v1/drafts/{draft_ok}/confirm",
                        headers={**_csrf(), "Idempotency-Key": key_ok},
                        json={"expectedVersion": 1, "demoPin": canary_pin},
                    )
                    assert r_conf_ok.status_code == 200
                    captured_bodies.append(r_conf_ok.text)
                    tx_ok = r_conf_ok.json()["data"]["transactionId"]

                    # Reduce remaining balance below 5M so Flow 2 hits INSUFFICIENT_FUNDS
                    r_turn_warm = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Chuyển cho Bình 200 nghìn"},
                    )
                    assert r_turn_warm.status_code == 200
                    d_warm = r_turn_warm.json()["data"]["draftId"]
                    key_warm = str(uuid4())
                    used_keys.append(key_warm)
                    assert (
                        await client.post(
                            f"/api/v1/drafts/{d_warm}/confirm",
                            headers={**_csrf(), "Idempotency-Key": key_warm},
                            json={"expectedVersion": 1, "demoPin": canary_pin},
                        )
                    ).status_code == 200

                    # Flow 2: Blocked transfer (INSUFFICIENT_FUNDS on 4.8M remaining)
                    r_turn2 = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={
                            "text": (
                                f"Chuyển cho An 5 triệu __Host-trustpay_sid={canary_sid_text}"
                            )
                        },
                    )
                    assert r_turn2.status_code == 200
                    captured_bodies.append(r_turn2.text)
                    corr_blk = r_turn2.json()["data"]["correlationId"]
                    draft_blk = r_turn2.json()["data"]["draftId"]

                    key_blk = str(uuid4())
                    used_keys.append(key_blk)
                    r_conf_blk = await client.post(
                        f"/api/v1/drafts/{draft_blk}/confirm",
                        headers={**_csrf(), "Idempotency-Key": key_blk},
                        json={"expectedVersion": 1, "demoPin": canary_pin},
                    )
                    assert r_conf_blk.status_code == 422
                    captured_bodies.append(r_conf_blk.text)

                    # Verify correlation chains via GET /api/v1/security/events
                    r_ev_ok = await client.get(
                        f"/api/v1/security/events?correlationId={corr_ok}"
                    )
                    assert r_ev_ok.status_code == 200
                    captured_bodies.append(r_ev_ok.text)
                    ev_ok_items = r_ev_ok.json()["data"]["items"]
                    assert {e["action"] for e in ev_ok_items} == {
                        "TURN_RECORDED",
                        "DRAFT_PREPARED",
                        "POLICY_EVALUATED",
                        "LEDGER_COMMITTED",
                    }
                    assert all(e["correlationId"] == corr_ok for e in ev_ok_items)
                    committed_ev = next(
                        e for e in ev_ok_items if e["action"] == "LEDGER_COMMITTED"
                    )
                    assert committed_ev["transactionId"] == tx_ok

                    r_ev_blk = await client.get(
                        f"/api/v1/security/events?correlationId={corr_blk}"
                    )
                    assert r_ev_blk.status_code == 200
                    captured_bodies.append(r_ev_blk.text)
                    ev_blk_items = r_ev_blk.json()["data"]["items"]
                    assert {e["action"] for e in ev_blk_items} == {
                        "TURN_RECORDED",
                        "DRAFT_PREPARED",
                        "POLICY_EVALUATED",
                        "CONFIRMATION_FINALIZED",
                    }
                    assert all(e["correlationId"] == corr_blk for e in ev_blk_items)
                    assert all(e["transactionId"] is None for e in ev_blk_items)

                    r_rec = await client.get(f"/api/v1/transactions/{tx_ok}")
                    captured_bodies.append(r_rec.text)

            # Inspect DB tables directly via migrator_engine
            db_dumps: list[str] = []
            with migrator_engine.connect() as mconn:
                for sql in (
                    "SELECT content_redacted FROM messages",
                    "SELECT reason_code, safe_metadata::text FROM security_events",
                    "SELECT display_data::text FROM receipts",
                    "SELECT note, snapshot_data::text FROM draft_versions",
                ):
                    for row in mconn.execute(text(sql)).all():
                        db_dumps.extend(str(col) for col in row if col is not None)

            forbidden_secrets = [
                canary_pin,
                canary_hmac,
                canary_note,
                canary_bearer,
                canary_sid_text,
                session_cookie,
                *used_keys,
            ]
            all_surfaces = [
                *captured_bodies,
                *db_dumps,
                *log_handler.lines,
                *(sp + "\n" + up for sp, up in llm_recorder.calls),
            ]
            for secret in forbidden_secrets:
                for surface in all_surfaces:
                    assert secret not in surface, f"Canary leak detected for '{secret}'!"

            assert_financial_oracle(migrator_engine)
        finally:
            http_logger.removeHandler(log_handler)
            migrator_engine.dispose()


async def test_vt12_zero_db_locks_held_during_llm_inference() -> None:
    """VT-12/*: Verify zero active DB transactions or row locks during LLM inference."""
    with disposable_pg16_database() as pg_env:
        settings = Settings(
            environment="test",
            database_url=pg_env.runtime_async_url,
            allowed_origins_raw=ORIGIN,
            cookie_secure=True,
            expose_openapi=False,
            enable_internal_readyz=True,
            expected_alembic_revision="0005_daily_assistant_usage",
            public_confirm_enabled=True,
            mandate_hmac_key="m3-vt12-lock-check-hmac-key-32-bytes!!",
        )
        app = create_app(settings, use_null_pool=True)
        inspector_llm = _LockInspectingLLMAdapter(pg_env.migrator_sync_url)
        app.state.llm_adapter = inspector_llm
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)
        try:
            async with app.router.lifespan_context(app):
                transport = ASGITransport(app=app)
                async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
                    assert (
                        await client.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    conv_id = UUID(
                        (await client.post("/api/v1/conversations", headers=_csrf())).json()[
                            "data"
                        ]["conversationId"]
                    )
                    r_turn = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Chuyển cho mẹ 500 nghìn"},
                    )
                    assert r_turn.status_code == 200
                    assert r_turn.json()["data"]["outcome"] == "DRAFT_READY"
                    assert inspector_llm.inspected_count == 1
                    assert inspector_llm.violations == []
                    assert_financial_oracle(migrator_engine)
        finally:
            inspector_llm.dispose()
            migrator_engine.dispose()
