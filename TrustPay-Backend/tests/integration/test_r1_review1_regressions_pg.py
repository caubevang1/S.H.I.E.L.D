from __future__ import annotations

import asyncio
import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from app.core.config import Settings
from app.main import create_app
from app.modules.agentshield.gateway import ToolGateway
from app.modules.agentshield.mandate import parse_idempotency_key_digest
from app.modules.agentshield.ports import AuthenticatedContext
from app.modules.transaction import confirm_service
from app.modules.transaction.reconciliation import reconcile_expired_pending_confirmations
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from tests.integration.financial_oracle import SteppableDbClock, assert_financial_oracle
from tests.integration.pg_harness import disposable_pg16_database

ORIGIN = "https://localhost"
REPO_ROOT = Path(__file__).resolve().parents[3]


def _csrf() -> dict[str, str]:
    return {"Origin": ORIGIN, "X-TrustPay-Request": "web"}


def _base_settings(db_url: str, **overrides: Any) -> Settings:
    kwargs: dict[str, Any] = {
        "environment": "test",
        "database_url": db_url,
        "allowed_origins_raw": ORIGIN,
        "cookie_secure": True,
        "expose_openapi": False,
        "enable_internal_readyz": True,
        "expected_alembic_revision": "0005_daily_assistant_usage",
        "public_confirm_enabled": True,
        "seed_profile": "STANDARD_10M",
        "mandate_hmac_key": "r1-review1-regression-hmac-key-32b!!",
        "session_rate_limit_max": 100,
    }
    kwargs.update(overrides)
    return Settings(**kwargs)


def _gen_valid_webm(tmp_path: Path) -> bytes:
    out = tmp_path / "r1_valid.webm"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1.2",
            "-c:a",
            "libopus",
            "-f",
            "webm",
            str(out),
        ],
        check=True,
        capture_output=True,
    )
    return out.read_bytes()


async def test_r1_03_live_wiring_semaphore_concurrency_timeout_and_cancel_pg(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R1-03: Real create_app(live) wiring routes STT/TTS/LLM through single adapter semaphore."""
    valid_webm = _gen_valid_webm(tmp_path)

    for limit in (1, 2):
        active = 0
        max_active = 0

        async def _live_mock_handler(request: httpx.Request) -> httpx.Response:
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            try:
                await asyncio.sleep(0.08)
                if "speech.microsoft.com" in str(request.url):
                    return httpx.Response(
                        200,
                        headers={"Content-Type": "audio/mpeg"},
                        content=b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x01" * 32,
                    )
                if b"inlineData" in request.content:
                    out_json: dict[str, object] = {"transcript": "Chuyển cho mẹ 500 nghìn"}
                else:
                    out_json = {
                        "intent": "QUERY",
                        "status": "ANSWER_ONLY",
                        "slots": {"queryType": "WALLET_BALANCE"},
                        "missingFields": [],
                        "clarifyingQuestion": None,
                    }
                return httpx.Response(
                    200,
                    json={
                        "candidates": [
                            {
                                "finishReason": "STOP",
                                "content": {"parts": [{"text": json.dumps(out_json)}]},
                            }
                        ]
                    },
                )
            finally:
                active -= 1

        orig_async_client = httpx.AsyncClient
        transport = httpx.MockTransport(_live_mock_handler)

        def _make_mock_client(
            *args: Any,
            _orig: type[httpx.AsyncClient] = orig_async_client,
            _tr: httpx.MockTransport = transport,
            **kwargs: Any,
        ) -> httpx.AsyncClient:
            clean_kwargs = {k: v for k, v in kwargs.items() if k != "transport"}
            return _orig(*args, transport=_tr, **clean_kwargs)

        monkeypatch.setattr("app.main.httpx.AsyncClient", _make_mock_client)

        with disposable_pg16_database() as pg_env:
            app = create_app(
                _base_settings(
                    pg_env.runtime_async_url,
                    provider_mode="live",
                    gemini_api_key="test-gem-key",
                    azure_speech_key="test-az-key",
                    provider_concurrency_limit=limit,
                    stt_timeout_seconds=2.0,
                    tts_timeout_seconds=2.0,
                ),
                use_null_pool=True,
            )
            async with app.router.lifespan_context(app):
                api_transport = ASGITransport(app=app)
                async with AsyncClient(transport=api_transport, base_url=ORIGIN) as client:
                    assert (
                        await client.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    conv_id = (
                        await client.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]

                    turn = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Số dư ví còn bao nhiêu?"},
                    )
                    assert turn.status_code == 200
                    resp_id = turn.json()["data"]["responseId"]

                    # Fire STT + TTS + LLM concurrently through real live-wired FastAPI endpoints
                    r_stt, r_tts, r_llm = await asyncio.gather(
                        client.post(
                            "/api/v1/voice/transcriptions",
                            headers=_csrf(),
                            files={"audio": ("clip.webm", valid_webm, "audio/webm")},
                        ),
                        client.post(
                            "/api/v1/voice/speech",
                            headers=_csrf(),
                            json={"responseId": resp_id},
                        ),
                        client.post(
                            f"/api/v1/conversations/{conv_id}/messages",
                            headers=_csrf(),
                            json={"text": "Số dư ví còn bao nhiêu?"},
                        ),
                    )
                    assert r_stt.status_code == 200
                    assert r_tts.status_code == 200
                    assert r_llm.status_code == 200
                    assert max_active <= limit
                    assert app.state.provider_semaphore._value == limit

                    # At limit=1, verify queued timeout returns 503 PROVIDER_TIMEOUT & keeps permit
                    if limit == 1:
                        app.state.settings.tts_timeout_seconds = 0.02
                        r_slow = asyncio.create_task(
                            client.post(
                                "/api/v1/voice/transcriptions",
                                headers=_csrf(),
                                files={"audio": ("clip.webm", valid_webm, "audio/webm")},
                            )
                        )
                        await asyncio.sleep(0.01)
                        r_timeout = await client.post(
                            "/api/v1/voice/speech",
                            headers=_csrf(),
                            json={"responseId": resp_id},
                        )
                        assert r_timeout.status_code == 503
                        assert r_timeout.json()["error"]["code"] == "PROVIDER_TIMEOUT"
                        assert (await r_slow).status_code == 200
                        assert app.state.provider_semaphore._value == 1

                        # Reset TTS timeout and verify recovery works immediately
                        app.state.settings.tts_timeout_seconds = 2.0
                        r_recover = await client.post(
                            "/api/v1/voice/speech",
                            headers=_csrf(),
                            json={"responseId": resp_id},
                        )
                        assert r_recover.status_code == 200
                        assert app.state.provider_semaphore._value == 1
        monkeypatch.undo()


async def test_r1_07_privacy_guardian_api_db_and_next_turn_slots_pg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R1-07: API answer, DB messages, pending state_data, and next-turn prompt redact canaries."""
    captured_payloads: list[str] = []

    class _CanaryReplyLLM:
        model_id = "canary-test-llm"
        provider_name = "mock"

        async def generate_structured(
            self,
            *,
            system_prompt: str,
            user_payload: str,
            json_schema: dict[str, object],
            max_output_tokens: int,
            timeout_seconds: float,
        ) -> str:
            captured_payloads.append(user_payload)
            if len(captured_payloads) == 1:
                return json.dumps({
                    "intent": "TRANSFER",
                    "status": "NEED_CLARIFICATION",
                    "slots": {
                        "recipientName": "An",
                        "note": "Mã PIN là 246810 CANARY_SLOT_R107",
                    },
                    "missingFields": ["amountVnd"],
                    "clarifyingQuestion": "Bạn chuyển bao nhiêu? Token CANARY_ANS_R107",
                })
            return json.dumps({
                "intent": "TRANSFER",
                "status": "READY_FOR_DRAFT",
                "slots": {"recipientName": "An", "amountVnd": 500000},
                "missingFields": [],
                "clarifyingQuestion": None,
            })

    with disposable_pg16_database() as pg_env:
        app = create_app(_base_settings(pg_env.runtime_async_url), use_null_pool=True)
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)
        try:
            async with app.router.lifespan_context(app):
                app.state.llm_adapter = _CanaryReplyLLM()
                transport = ASGITransport(app=app)
                async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
                    assert (
                        await client.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    conv_id = (
                        await client.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]

                    t1 = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Chuyển cho An với Bearer secretBearerToken99"},
                    )
                    assert t1.status_code == 200
                    ans1 = t1.json()["data"]["answer"]
                    assert "CANARY_ANS_R107" not in ans1
                    assert "[REDACTED_CREDENTIAL]" in ans1

                    with migrator_engine.connect() as mconn:
                        msg_rows = mconn.execute(
                            text(
                                "SELECT role, content_redacted FROM messages "
                                "ORDER BY created_at ASC"
                            )
                        ).all()
                        assert len(msg_rows) == 2
                        assert "secretBearerToken99" not in msg_rows[0][1]
                        assert msg_rows[1][1] == ans1
                        state_row: object = mconn.execute(
                            text("SELECT state_data FROM conversations WHERE id = :cid"),
                            {"cid": UUID(conv_id)},
                        ).scalar_one()
                        state_str = json.dumps(state_row, ensure_ascii=False)
                        assert "246810" not in state_str
                        assert "CANARY_SLOT_R107" not in state_str

                    # Turn 2: confirm slot passed into next-turn prompt is sanitized & 500000 intact
                    t2 = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "500000 đồng"},
                    )
                    assert t2.status_code == 200
                    assert t2.json()["data"]["outcome"] == "DRAFT_READY"
                    assert len(captured_payloads) == 2
                    assert "246810" not in captured_payloads[1]
                    assert "CANARY_SLOT_R107" not in captured_payloads[1]
                    assert "secretBearerToken99" not in captured_payloads[1]
                    assert "500000" in captured_payloads[1]
        finally:
            migrator_engine.dispose()


async def test_r1_08_query_transaction_clarification_and_ref_lookup_pg() -> None:
    """R1-08: Multi-tx session checks missing ref, bad ref, unknown UUID, exact UUID, latest."""
    with disposable_pg16_database() as pg_env:
        app = create_app(_base_settings(pg_env.runtime_async_url), use_null_pool=True)
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
                assert (
                    await client.post("/api/v1/demo/sessions", headers=_csrf())
                ).status_code == 201
                conv_id = (
                    await client.post("/api/v1/conversations", headers=_csrf())
                ).json()["data"]["conversationId"]

                # Commit two distinct transactions: Tx1 (Mẹ 500k) and Tx2 (An 200k)
                d1 = (
                    await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Chuyển cho mẹ 500 nghìn"},
                    )
                ).json()["data"]["draftId"]
                tx1_id = (
                    await client.post(
                        f"/api/v1/drafts/{d1}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                ).json()["data"]["transactionId"]

                d2 = (
                    await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Chuyển cho An 200 nghìn"},
                    )
                ).json()["data"]["draftId"]
                tx2_id = (
                    await client.post(
                        f"/api/v1/drafts/{d2}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                ).json()["data"]["transactionId"]

                # 1. Ambiguous query without ref or "gần nhất" -> NEEDS_CLARIFICATION
                q_amb = await client.post(
                    f"/api/v1/conversations/{conv_id}/messages",
                    headers=_csrf(),
                    json={"text": "Kiểm tra trạng thái giao dịch giúp tôi"},
                )
                assert q_amb.status_code == 200
                assert q_amb.json()["data"]["outcome"] == "NEEDS_CLARIFICATION"
                assert q_amb.json()["data"]["reasonCode"] == "MISSING_REQUIRED_FIELDS"

                # 2. Malformed transaction reference -> NEEDS_CLARIFICATION (never fallback latest)
                q_bad = await client.post(
                    f"/api/v1/conversations/{conv_id}/messages",
                    headers=_csrf(),
                    json={"text": "Kiểm tra giao dịch mã bad-ref-123"},
                )
                assert q_bad.status_code == 200
                assert q_bad.json()["data"]["outcome"] == "NEEDS_CLARIFICATION"
                assert q_bad.json()["data"]["reasonCode"] == "MISSING_REQUIRED_FIELDS"

                # 3. Valid UUID not in session -> reports not found without claiming empty session
                missing_uuid = str(uuid4())
                q_not_found = await client.post(
                    f"/api/v1/conversations/{conv_id}/messages",
                    headers=_csrf(),
                    json={"text": f"Kiểm tra giao dịch mã {missing_uuid}"},
                )
                assert q_not_found.status_code == 200
                assert q_not_found.json()["data"]["outcome"] == "ANSWERED"
                assert missing_uuid in q_not_found.json()["data"]["answer"]
                assert "Không tìm thấy" in q_not_found.json()["data"]["answer"]

                # 4. Valid UUID of Tx1 -> confirms Tx1 (Mẹ 500k), not Tx2
                q_tx1 = await client.post(
                    f"/api/v1/conversations/{conv_id}/messages",
                    headers=_csrf(),
                    json={"text": f"Kiểm tra giao dịch mã {tx1_id}"},
                )
                assert q_tx1.status_code == 200
                ans_tx1 = q_tx1.json()["data"]["answer"]
                assert tx1_id in ans_tx1
                assert "Mẹ" in ans_tx1
                assert "500.000" in ans_tx1
                assert "SUCCEEDED" in ans_tx1

                # 5. Explicit latest transaction query -> returns Tx2 (An 200k)
                q_latest = await client.post(
                    f"/api/v1/conversations/{conv_id}/messages",
                    headers=_csrf(),
                    json={"text": "Giao dịch gần nhất thành công chưa?"},
                )
                assert q_latest.status_code == 200
                ans_latest = q_latest.json()["data"]["answer"]
                assert tx2_id in ans_latest
                assert "An" in ans_latest
                assert "200.000" in ans_latest


async def test_r1_09_reconciliation_commit_error_dry_run_and_contention_pg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R1-09: dry_run uses would_expire_count; commit errors keep PENDING & inc error_count."""
    clock_ctl = SteppableDbClock()
    with clock_ctl.install(monkeypatch), disposable_pg16_database() as pg_env:
        app = create_app(_base_settings(pg_env.runtime_async_url), use_null_pool=True)
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)
        try:
            async with app.router.lifespan_context(app):
                transport = ASGITransport(app=app)
                async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
                    t0 = datetime(2026, 11, 25, 18, 0, 0, tzinfo=UTC)
                    clock_ctl.pin(t0)
                    assert (
                        await client.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    conv_id = (
                        await client.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]
                    draft_id = (
                        await client.post(
                            f"/api/v1/conversations/{conv_id}/messages",
                            headers=_csrf(),
                            json={"text": "Chuyển cho mẹ 250 nghìn"},
                        )
                    ).json()["data"]["draftId"]

                    with migrator_engine.connect() as mconn:
                        sess_row = mconn.execute(
                            text("SELECT id, subject_id, demo_pin_hash FROM demo_sessions LIMIT 1")
                        ).one()
                    key = str(uuid4())
                    await confirm_service._register_t1(
                        app.state.session_factory,
                        settings=app.state.settings,
                        session_id=sess_row[0],
                        expected_subject_id=sess_row[1],
                        expected_pin_hash=sess_row[2],
                        draft_id=UUID(draft_id),
                        expected_version=1,
                        key_digest=parse_idempotency_key_digest(key),
                    )

                    # Move past mandate TTL (120s)
                    clock_ctl.pin(t0 + timedelta(seconds=130))

                    # 1. dry_run=True counts would_expire_count=1 and expired_count=0
                    rec_dry = await reconcile_expired_pending_confirmations(
                        app.state.session_factory, dry_run=True
                    )
                    assert rec_dry.dry_run is True
                    assert rec_dry.would_expire_count == 1
                    assert rec_dry.expired_count == 0
                    assert rec_dry.error_count == 0

                    # 2. Simulate DB error during commit -> keeps PENDING, error_count=1
                    with migrator_engine.begin() as mconn:
                        mconn.execute(
                            text(
                                """
                                CREATE FUNCTION test_fail_reconcile_event()
                                RETURNS trigger LANGUAGE plpgsql AS $$
                                BEGIN
                                    RAISE EXCEPTION 'injected reconciliation db fault';
                                END;
                                $$;
                                CREATE TRIGGER trg_test_fail_reconcile_event
                                    BEFORE INSERT ON security_events
                                    FOR EACH ROW EXECUTE FUNCTION test_fail_reconcile_event();
                                """
                            )
                        )
                    try:
                        rec_err = await reconcile_expired_pending_confirmations(
                            app.state.session_factory
                        )
                        assert rec_err.expired_count == 0
                        assert rec_err.skipped_locked == 0
                        assert rec_err.error_count == 1
                        assert (
                            await client.get(
                                "/api/v1/confirmations/status?operation=TRANSFER",
                                headers={"Idempotency-Key": key},
                            )
                        ).json()["data"]["status"] == "PENDING"
                    finally:
                        with migrator_engine.begin() as mconn:
                            mconn.execute(
                                text(
                                    "DROP TRIGGER IF EXISTS trg_test_fail_reconcile_event "
                                    "ON security_events; "
                                    "DROP FUNCTION IF EXISTS test_fail_reconcile_event();"
                                )
                            )

                    # 3. Lock contention skips cleanly without incrementing error_count
                    with migrator_engine.begin() as lock_conn:
                        lock_conn.execute(
                            text("SELECT id FROM demo_sessions WHERE id = :sid FOR UPDATE"),
                            {"sid": sess_row[0]},
                        )
                        rec_locked = await reconcile_expired_pending_confirmations(
                            app.state.session_factory
                        )
                        assert rec_locked.skipped_locked == 1
                        assert rec_locked.expired_count == 0
                        assert rec_locked.error_count == 0

                    # 4. Clean run commits exactly once; subsequent run scans 0
                    rec_ok = await reconcile_expired_pending_confirmations(
                        app.state.session_factory
                    )
                    assert rec_ok.expired_count == 1
                    assert rec_ok.error_count == 0
                    assert (
                        await client.get(
                            "/api/v1/confirmations/status?operation=TRANSFER",
                            headers={"Idempotency-Key": key},
                        )
                    ).json()["data"]["status"] == "EXPIRED"
                    rec_again = await reconcile_expired_pending_confirmations(
                        app.state.session_factory
                    )
                    assert rec_again.scanned == 0
                    assert rec_again.expired_count == 0
                    assert_financial_oracle(migrator_engine)
        finally:
            migrator_engine.dispose()


async def test_r1_11_tool_gateway_strict_inputs_and_ai_clr13_boundary_pg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R1-11: ToolGateway rejects extra/wrong-type inputs before normalization; AI-CLR-13 locked."""
    clock_ctl = SteppableDbClock()
    with clock_ctl.install(monkeypatch), disposable_pg16_database() as pg_env:
        app = create_app(_base_settings(pg_env.runtime_async_url), use_null_pool=True)
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)
        try:
            async with app.router.lifespan_context(app):
                transport = ASGITransport(app=app)
                async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
                    # Seed at locked evaluationReferenceTimeUtc (2026-11-25)
                    ai_eval = json.loads(
                        (REPO_ROOT / "TrustPay-Datasets" / "ai-vietnamese-eval.v1.json").read_text(
                            encoding="utf-8"
                        )
                    )
                    clr13 = next(c for c in ai_eval["clearCases"] if c["caseId"] == "AI-CLR-13")
                    ref_dt = datetime.fromisoformat(
                        clr13["evaluationReferenceTimeUtc"].replace("Z", "+00:00")
                    )
                    clock_ctl.pin(ref_dt)
                    assert (
                        await client.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    conv_id = (
                        await client.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]

                    r_clr13_locked = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": clr13["inputText"]},
                    )
                    assert r_clr13_locked.status_code == 200
                    assert r_clr13_locked.json()["data"]["outcome"] == clr13["expectedOutcome"]

                    # Crossing month boundary (2026-11-30 23:55Z -> 2026-12-01 00:05Z) within
                    # active 2h session TTL keeps AI-CLR-13 consistent
                    client.cookies.clear()
                    clock_ctl.pin(datetime(2026, 11, 30, 23, 55, 0, tzinfo=UTC))
                    assert (
                        await client.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    conv_boundary = (
                        await client.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]
                    clock_ctl.pin(datetime(2026, 12, 1, 0, 5, 0, tzinfo=UTC))
                    r_clr13 = await client.post(
                        f"/api/v1/conversations/{conv_boundary}/messages",
                        headers=_csrf(),
                        json={"text": clr13["inputText"]},
                    )
                    assert r_clr13.status_code == 200
                    assert r_clr13.json()["data"]["outcome"] == clr13["expectedOutcome"]

                    # ToolGateway strict raw validation checks
                    with migrator_engine.connect() as mconn:
                        sess_row = mconn.execute(
                            text(
                                "SELECT id, subject_id FROM demo_sessions "
                                "ORDER BY created_at DESC LIMIT 1"
                            )
                        ).one()
                    ctx = AuthenticatedContext(
                        session_id=sess_row[0],
                        subject_id=sess_row[1],
                        conversation_id=UUID(conv_boundary),
                        correlation_id=uuid4(),
                        request_deadline_monotonic=1e12,
                    )
                    gw = ToolGateway(app.state.session_factory)
                    contacts = await gw.find_contacts(ctx, query="An")
                    an_id = contacts[0]["contactId"]
                    merchants = await gw.list_merchants(ctx, category="CINEMA")
                    verified_m = next(m for m in merchants if m["verified"])
                    cat = await gw.get_catalog(ctx, merchant_id=UUID(str(verified_m["merchantId"])))
                    cat_items = cat["items"]
                    assert isinstance(cat_items, list)
                    ticket_id = str(cat_items[0]["itemId"])

                    from app.core.errors import TrustPayError

                    # Fresh ToolGateway per turn so MAX_TOOL_CALLS_PER_TURN=5 is not exceeded
                    gw_strict = ToolGateway(app.state.session_factory)

                    # Extra keys rejected on propose_draft and quote_cart
                    with pytest.raises(TrustPayError) as e_extra:
                        await gw_strict.propose_draft(
                            ctx,
                            operation="TRANSFER",
                            payload={
                                "contactId": an_id,
                                "amountVnd": 50_000,
                                "skipPin": True,
                            },
                        )
                    assert e_extra.value.code == "BUSINESS_VALIDATION_FAILED"

                    # Wrong type on note or amountVnd rejected before normalization
                    with pytest.raises(TrustPayError) as e_note:
                        await gw_strict.propose_draft(
                            ctx,
                            operation="TRANSFER",
                            payload={"contactId": an_id, "amountVnd": 50_000, "note": 12345},
                        )
                    assert e_note.value.code == "BUSINESS_VALIDATION_FAILED"

                    with pytest.raises(TrustPayError) as e_str_amt:
                        await gw_strict.propose_draft(
                            ctx,
                            operation="TRANSFER",
                            payload={"contactId": an_id, "amountVnd": "50000"},
                        )
                    assert e_str_amt.value.code == "BUSINESS_VALIDATION_FAILED"

                    with pytest.raises(TrustPayError) as e_cart_extra:
                        await gw_strict.quote_cart(
                            ctx,
                            merchant_id=UUID(str(verified_m["merchantId"])),
                            items=[{"itemId": ticket_id, "quantity": 1, "unitPriceVnd": 1}],
                        )
                    assert e_cart_extra.value.code == "BUSINESS_VALIDATION_FAILED"

                    # Valid strict DTO succeeds cleanly
                    ok_draft = await gw_strict.propose_draft(
                        ctx,
                        operation="TRANSFER",
                        payload={"contactId": an_id, "amountVnd": 50_000, "note": "Hợp lệ"},
                    )
                    assert ok_draft["totalVnd"] == 50_000
        finally:
            migrator_engine.dispose()


async def test_r1_13_default_session_rate_limit_quota_pg() -> None:
    """R1-13: Default session creation quota (10 per 600s per IP) returns 429 on 11th call."""
    with disposable_pg16_database() as pg_env:
        default_settings = Settings(
            environment="test",
            database_url=pg_env.runtime_async_url,
            allowed_origins_raw=ORIGIN,
            cookie_secure=True,
            expected_alembic_revision="0005_daily_assistant_usage",
            mandate_hmac_key="r1-quota-test-hmac-key-32-bytes-long!!",
        )
        assert default_settings.session_rate_limit_max == 10
        app = create_app(default_settings, use_null_pool=True)
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
                for _ in range(10):
                    client.cookies.clear()
                    r_ok = await client.post("/api/v1/demo/sessions", headers=_csrf())
                    assert r_ok.status_code == 201
                client.cookies.clear()
                r_11 = await client.post("/api/v1/demo/sessions", headers=_csrf())
                assert r_11.status_code == 429
                assert r_11.json()["error"]["code"] == "RATE_LIMITED"
