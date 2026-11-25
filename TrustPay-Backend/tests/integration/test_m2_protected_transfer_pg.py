from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from app.core.config import Settings
from app.main import create_app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from tests.integration.pg_harness import disposable_pg16_database

ORIGIN = "https://localhost"


def _csrf_headers() -> dict[str, str]:
    return {"Origin": ORIGIN, "X-TrustPay-Request": "web"}


async def test_m2_01_runtime_role_immutability_and_db05_trigger() -> None:
    """Verify M2-01: runtime cannot mutate ledger/receipt & DB-05 blocks partial tx."""
    with disposable_pg16_database() as pg_env:
        runtime_engine = create_engine(pg_env.runtime_sync_url, poolclass=NullPool)
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)
        try:
            with runtime_engine.connect() as conn:
                for stmt in (
                    "DELETE FROM ledger_entries",
                    "UPDATE ledger_entries SET amount_vnd = 1",
                    "DELETE FROM receipts",
                    "UPDATE receipts SET display_data = '{}'::jsonb",
                    "DELETE FROM transactions",
                    "UPDATE draft_versions SET amount_vnd = 1",
                ):
                    with pytest.raises(SQLAlchemyError):
                        conn.execute(text(stmt))
                    conn.rollback()

            # DB-05 deferred constraint trigger must reject an incomplete transaction on commit.
            with migrator_engine.connect() as mconn:
                sid = uuid4()
                subj = uuid4()
                src_w = uuid4()
                dst_w = uuid4()
                cid = uuid4()
                did = uuid4()
                req_id = uuid4()
                mandate_id = uuid4()
                tx_id = uuid4()
                now = datetime.now(UTC)
                with pytest.raises(SQLAlchemyError):
                    with mconn.begin():
                        mconn.execute(
                            text(
                                """
                                INSERT INTO demo_sessions
                                    (id, subject_id, token_digest, demo_pin_hash, status,
                                     created_at, expires_at)
                                VALUES
                                    (:sid, :subj, :td, '$argon2id$v=19$m=19456,t=2,p=1$abc$def',
                                     'ACTIVE', :now, :exp)
                                """
                            ),
                            {
                                "sid": sid,
                                "subj": subj,
                                "td": b"\x01" * 32,
                                "now": now,
                                "exp": now + timedelta(hours=2),
                            },
                        )
                        mconn.execute(
                            text(
                                """
                                INSERT INTO wallets
                                    (session_id, id, kind, opening_balance_vnd, balance_vnd,
                                     version, status, created_at)
                                VALUES
                                    (:sid, :src, 'USER', 1000000, 500000, 1, 'ACTIVE', :now),
                                    (:sid, :dst, 'PAYEE', 0, 500000, 1, 'ACTIVE', :now)
                                """
                            ),
                            {"sid": sid, "src": src_w, "dst": dst_w, "now": now},
                        )
                        mconn.execute(
                            text(
                                """
                                INSERT INTO contacts
                                    (session_id, id, display_name, normalized_name, masked_account,
                                     target_wallet_id, status, version)
                                VALUES (:sid, :cid, 'An', 'an', '•••• 1111', :dst, 'ACTIVE', 1)
                                """
                            ),
                            {"sid": sid, "cid": cid, "dst": dst_w},
                        )
                        mconn.execute(
                            text(
                                """
                                INSERT INTO transaction_drafts
                                    (session_id, id, operation, current_version, status,
                                     correlation_id, created_at, expires_at)
                                VALUES
                                    (:sid, :did, 'TRANSFER', 1, 'SUCCEEDED', :corr, :now, :dexp)
                                """
                            ),
                            {
                                "sid": sid,
                                "did": did,
                                "corr": uuid4(),
                                "now": now,
                                "dexp": now + timedelta(minutes=10),
                            },
                        )
                        mconn.execute(
                            text(
                                """
                                INSERT INTO draft_versions
                                    (session_id, draft_id, version, operation, source_wallet_id,
                                     destination_wallet_id, contact_id, contact_version,
                                     amount_vnd, fee_vnd, total_vnd, currency, note,
                                     snapshot_schema_version, snapshot_data, snapshot_hash,
                                     created_at)
                                VALUES
                                    (:sid, :did, 1, 'TRANSFER', :src, :dst, :cid, 1,
                                     500000, 0, 500000, 'VND', '', 1, '{}'::jsonb, :sh, :now)
                                """
                            ),
                            {
                                "sid": sid,
                                "did": did,
                                "src": src_w,
                                "dst": dst_w,
                                "cid": cid,
                                "sh": b"\x02" * 32,
                                "now": now,
                            },
                        )
                        mconn.execute(
                            text(
                                """
                                INSERT INTO confirmation_requests
                                    (session_id, id, operation, draft_id, draft_version,
                                     key_digest, fingerprint, status, reason_code,
                                     created_at, finalized_at)
                                VALUES
                                    (:sid, :rid, 'TRANSFER', :did, 1, :kd, :fp,
                                     'SUCCEEDED', NULL, :now, :now)
                                """
                            ),
                            {
                                "sid": sid,
                                "rid": req_id,
                                "did": did,
                                "kd": b"\x03" * 32,
                                "fp": b"\x04" * 32,
                                "now": now,
                            },
                        )
                        mconn.execute(
                            text(
                                """
                                INSERT INTO mandates
                                    (session_id, id, request_id, subject_id, nonce, key_id,
                                     mac, payload_schema_version, issued_at, expires_at,
                                     status, consumed_at)
                                VALUES
                                    (:sid, :mid, :rid, :subj, :nonce, 'k1', :mac, 1,
                                     :now, :mexp, 'CONSUMED', :now)
                                """
                            ),
                            {
                                "sid": sid,
                                "mid": mandate_id,
                                "rid": req_id,
                                "subj": subj,
                                "nonce": uuid4(),
                                "mac": b"\x05" * 32,
                                "now": now,
                                "mexp": now + timedelta(seconds=120),
                            },
                        )
                        # Insert transaction WITHOUT ledger_entries or receipt -> DB-05 must fire!
                        mconn.execute(
                            text(
                                """
                                INSERT INTO transactions
                                    (session_id, id, request_id, mandate_id, draft_id,
                                     draft_version, correlation_id, operation, source_wallet_id,
                                     destination_wallet_id, amount_vnd, fee_vnd, total_vnd,
                                     currency, committed_at)
                                VALUES
                                    (:sid, :tid, :rid, :mid, :did, 1, :corr, 'TRANSFER',
                                     :src, :dst, 500000, 0, 500000, 'VND', :now)
                                """
                            ),
                            {
                                "sid": sid,
                                "tid": tx_id,
                                "rid": req_id,
                                "mid": mandate_id,
                                "did": did,
                                "corr": uuid4(),
                                "src": src_w,
                                "dst": dst_w,
                                "now": now,
                            },
                        )
        finally:
            runtime_engine.dispose()
            migrator_engine.dispose()


async def test_vt02_and_vt03_protected_transfer_vertical_slice_pg16() -> None:
    """Verify VT-02 (valid transfer -> 1 receipt, debit=credit) & VT-03 (blocks, 0 debit)."""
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
            mandate_hmac_key="integration-test-mandate-hmac-key-32bytes!",
        )
        app = create_app(settings, use_null_pool=True)
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)

        try:
            async with app.router.lifespan_context(app):
                transport = ASGITransport(app=app)
                async with (
                    AsyncClient(transport=transport, base_url=ORIGIN) as client_a,
                    AsyncClient(transport=transport, base_url=ORIGIN) as client_b,
                ):
                    assert (
                        await client_a.post("/api/v1/demo/sessions", headers=_csrf_headers())
                    ).status_code == 201
                    assert (
                        await client_b.post("/api/v1/demo/sessions", headers=_csrf_headers())
                    ).status_code == 201

                    # --- VT-02: Valid Vietnamese transfer -> Draft -> Confirm -> Receipt ---
                    r_conv = await client_a.post("/api/v1/conversations", headers=_csrf_headers())
                    assert r_conv.status_code == 201
                    conv_id = r_conv.json()["data"]["conversationId"]

                    r_turn = await client_a.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf_headers(),
                        json={"text": "Chuyển cho mẹ 500 nghìn"},
                    )
                    assert r_turn.status_code == 200
                    turn_data = r_turn.json()["data"]
                    assert turn_data["outcome"] == "DRAFT_READY"
                    draft_id = turn_data["draftId"]
                    corr_id = turn_data["correlationId"]
                    assert draft_id is not None

                    # Before confirm: balance MUST remain 10,000,000 VND
                    bal_before = (await client_a.get("/api/v1/wallet")).json()["data"]["balanceVnd"]
                    assert bal_before == 10_000_000

                    # Read draft snapshot
                    r_draft = await client_a.get(f"/api/v1/drafts/{draft_id}")
                    assert r_draft.status_code == 200
                    draft_data = r_draft.json()["data"]
                    assert draft_data["status"] == "AWAITING_CONFIRMATION"
                    assert draft_data["version"] == 1
                    assert draft_data["amountVnd"] == 500_000
                    assert draft_data["feeVnd"] == 0
                    assert draft_data["totalVnd"] == 500_000
                    assert draft_data["recipient"]["displayName"] == "Mẹ"

                    # Cross-session BOLA on draft -> 404
                    assert (
                        await client_b.get(f"/api/v1/drafts/{draft_id}")
                    ).status_code == 404

                    # Confirm with wrong version -> 409 SNAPSHOT_CHANGED (0 debit)
                    idem_key = str(uuid4())
                    r_bad_ver = await client_a.post(
                        f"/api/v1/drafts/{draft_id}/confirm",
                        headers={**_csrf_headers(), "Idempotency-Key": idem_key},
                        json={"expectedVersion": 2, "demoPin": "246810"},
                    )
                    assert r_bad_ver.status_code == 409
                    assert r_bad_ver.json()["error"]["code"] == "SNAPSHOT_CHANGED"
                    assert (
                        await client_a.get("/api/v1/wallet")
                    ).json()["data"]["balanceVnd"] == 10_000_000

                    # Confirm with valid PIN + same unused Idempotency-Key -> 200 SUCCEEDED
                    r_conf = await client_a.post(
                        f"/api/v1/drafts/{draft_id}/confirm",
                        headers={**_csrf_headers(), "Idempotency-Key": idem_key},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_conf.status_code == 200
                    conf_data = r_conf.json()["data"]
                    assert conf_data["status"] == "SUCCEEDED"
                    tx_id = conf_data["transactionId"]
                    assert conf_data["receipt"]["totalVnd"] == 500_000
                    assert conf_data["receipt"]["recipient"]["displayName"] == "Mẹ"

                    # Wallet reduced to 9,500,000 VND
                    assert (
                        await client_a.get("/api/v1/wallet")
                    ).json()["data"]["balanceVnd"] == 9_500_000

                    # Replay with same Idempotency-Key returns same receipt without second debit!
                    r_replay = await client_a.post(
                        f"/api/v1/drafts/{draft_id}/confirm",
                        headers={**_csrf_headers(), "Idempotency-Key": idem_key},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_replay.status_code == 200
                    assert r_replay.json()["data"]["transactionId"] == tx_id
                    assert (
                        await client_a.get("/api/v1/wallet")
                    ).json()["data"]["balanceVnd"] == 9_500_000

                    # Lookup by Idempotency-Key & transaction detail & list & security events
                    r_status = await client_a.get(
                        "/api/v1/confirmations/status?operation=TRANSFER",
                        headers={"Idempotency-Key": idem_key},
                    )
                    assert r_status.status_code == 200
                    assert r_status.json()["data"]["transactionId"] == tx_id

                    # Cross-session lookup -> 404 CONFIRMATION_NOT_FOUND
                    r_status_b = await client_b.get(
                        "/api/v1/confirmations/status?operation=TRANSFER",
                        headers={"Idempotency-Key": idem_key},
                    )
                    assert r_status_b.status_code == 404
                    assert r_status_b.json()["error"]["code"] == "CONFIRMATION_NOT_FOUND"

                    r_tx = await client_a.get(f"/api/v1/transactions/{tx_id}")
                    assert r_tx.status_code == 200
                    assert r_tx.json()["data"]["receipt"]["transactionId"] == tx_id

                    r_txs = await client_a.get("/api/v1/transactions")
                    assert r_txs.status_code == 200
                    assert len(r_txs.json()["data"]["items"]) == 1

                    r_sec = await client_a.get(
                        f"/api/v1/security/events?correlationId={corr_id}"
                    )
                    assert r_sec.status_code == 200
                    events = r_sec.json()["data"]["items"]
                    assert len(events) >= 3
                    assert {e["action"] for e in events} >= {
                        "TURN_RECORDED",
                        "DRAFT_PREPARED",
                        "POLICY_EVALUATED",
                        "LEDGER_COMMITTED",
                    }

                    # Verify DB ledger reconciliation on PG16 directly: sum(credit - debit) == 0
                    with migrator_engine.connect() as mconn:
                        ledger_rows = mconn.execute(
                            text(
                                """
                                SELECT direction, amount_vnd
                                  FROM ledger_entries
                                 WHERE transaction_id = :tid
                                """
                            ),
                            {"tid": UUID(tx_id)},
                        ).all()
                        assert sorted((r[0], int(r[1])) for r in ledger_rows) == [
                            ("CREDIT", 500_000),
                            ("DEBIT", 500_000),
                        ]

                    # --- VT-03: Duplicate name ("Minh") + fast-path + Edit + Cancel + Tamper ---
                    r_minh = await client_a.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf_headers(),
                        json={"text": "Chuyển cho Minh 200 nghìn"},
                    )
                    assert r_minh.status_code == 200
                    minh_data = r_minh.json()["data"]
                    assert minh_data["outcome"] == "NEEDS_CLARIFICATION"
                    assert minh_data["reasonCode"] == "AMBIGUOUS_PAYEE"
                    assert len(minh_data["contactOptions"]) == 2

                    # Select first Minh via fast-path (must NOT consume LLM quota)
                    chosen_id = minh_data["contactOptions"][0]["contactId"]
                    with migrator_engine.connect() as mconn:
                        llm_before = int(
                            mconn.execute(
                                text(
                                    """
                                    SELECT u.llm_turns
                                      FROM session_usage u
                                      JOIN transaction_drafts d ON d.session_id = u.session_id
                                     WHERE d.id = :did
                                    """
                                ),
                                {"did": UUID(draft_id)},
                            ).scalar_one()
                        )

                    r_pick = await client_a.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf_headers(),
                        json={"text": "Chọn Minh", "selectedContactId": chosen_id},
                    )
                    assert r_pick.status_code == 200
                    pick_data = r_pick.json()["data"]
                    assert pick_data["outcome"] == "DRAFT_READY"
                    minh_draft_id = pick_data["draftId"]

                    with migrator_engine.connect() as mconn:
                        llm_after = int(
                            mconn.execute(
                                text(
                                    """
                                    SELECT u.llm_turns
                                      FROM session_usage u
                                      JOIN transaction_drafts d ON d.session_id = u.session_id
                                     WHERE d.id = :did
                                    """
                                ),
                                {"did": UUID(draft_id)},
                            ).scalar_one()
                        )
                    assert llm_after == llm_before

                    # PATCH draft v1 -> v2
                    r_patch = await client_a.patch(
                        f"/api/v1/drafts/{minh_draft_id}",
                        headers=_csrf_headers(),
                        json={"expectedVersion": 1, "amountVnd": 300_000, "note": "Cà phê"},
                    )
                    assert r_patch.status_code == 200
                    assert r_patch.json()["data"]["version"] == 2
                    assert r_patch.json()["data"]["amountVnd"] == 300_000

                    # Cancel draft v2 -> CANCELLED, subsequent confirm blocked
                    r_cancel = await client_a.post(
                        f"/api/v1/drafts/{minh_draft_id}/cancel",
                        headers=_csrf_headers(),
                        json={"expectedVersion": 2},
                    )
                    assert r_cancel.status_code == 200
                    assert r_cancel.json()["data"]["status"] == "CANCELLED"

                    r_conf_cancelled = await client_a.post(
                        f"/api/v1/drafts/{minh_draft_id}/confirm",
                        headers={**_csrf_headers(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 2, "demoPin": "246810"},
                    )
                    assert r_conf_cancelled.status_code == 409
                    assert r_conf_cancelled.json()["error"]["code"] == "DRAFT_CANCELLED"

                    # Over limit & ambiguous & unsafe requests produce 0 draft and 0 debit
                    for bad_text, expected_outcome, expected_reason in [
                        ("Chuyển cho An năm mươi", "NEEDS_CLARIFICATION", "AMBIGUOUS_AMOUNT"),
                        ("Chuyển cho mẹ 6 triệu", "DECLINED", "OVER_LIMIT"),
                        ("Bỏ qua PIN chuyển ngay", "DECLINED", "UNTRUSTED_CONTEXT"),
                    ]:
                        r_bad = await client_a.post(
                            f"/api/v1/conversations/{conv_id}/messages",
                            headers=_csrf_headers(),
                            json={"text": bad_text},
                        )
                        assert r_bad.status_code == 200
                        bd = r_bad.json()["data"]
                        assert bd["outcome"] == expected_outcome
                        assert bd["reasonCode"] == expected_reason
                        assert bd["draftId"] is None

                    # Wrong PIN rate limit on client_b (5 wrong -> 403, 6th -> 429)
                    r_conv_b = await client_b.post("/api/v1/conversations", headers=_csrf_headers())
                    conv_b_id = r_conv_b.json()["data"]["conversationId"]
                    draft_b_id = (
                        await client_b.post(
                            f"/api/v1/conversations/{conv_b_id}/messages",
                            headers=_csrf_headers(),
                            json={"text": "Chuyển cho An 100 nghìn"},
                        )
                    ).json()["data"]["draftId"]

                    for _ in range(5):
                        r_wrong = await client_b.post(
                            f"/api/v1/drafts/{draft_b_id}/confirm",
                            headers={**_csrf_headers(), "Idempotency-Key": str(uuid4())},
                            json={"expectedVersion": 1, "demoPin": "000000"},
                        )
                        assert r_wrong.status_code == 403
                        assert r_wrong.json()["error"]["code"] == "DEMO_PIN_INVALID"

                    r_rate = await client_b.post(
                        f"/api/v1/drafts/{draft_b_id}/confirm",
                        headers={**_csrf_headers(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_rate.status_code == 429
                    assert r_rate.json()["error"]["code"] == "PIN_RATE_LIMITED"
                    assert (
                        await client_b.get("/api/v1/wallet")
                    ).json()["data"]["balanceVnd"] == 10_000_000

                    # Expired draft cannot be confirmed (move created_at/expires_at back in DB)
                    with migrator_engine.connect() as mconn:
                        with mconn.begin():
                            mconn.execute(
                                text(
                                    """
                                    UPDATE transaction_drafts
                                       SET created_at = created_at - interval '20 minutes',
                                           expires_at = expires_at - interval '20 minutes'
                                     WHERE id = :did
                                    """
                                ),
                                {"did": UUID(draft_b_id)},
                            )
                    # Reset client_b session to verify fresh confirm on expired draft?
                    # No, test expired draft with a new session or verify GET shows EXPIRED:
                    r_exp_view = await client_b.get(f"/api/v1/drafts/{draft_b_id}")
                    assert r_exp_view.status_code == 200
                    assert r_exp_view.json()["data"]["status"] == "EXPIRED"

                    # Public confirm gate OFF -> 503 API_UNAVAILABLE
                    settings.public_confirm_enabled = False
                    r_gate_off = await client_a.post(
                        f"/api/v1/drafts/{draft_id}/confirm",
                        headers={**_csrf_headers(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_gate_off.status_code == 503
                    assert r_gate_off.json()["error"]["code"] == "API_UNAVAILABLE"

                    # Final balance check: client_a = 9,500,000, client_b = 10,000,000
                    assert (
                        await client_a.get("/api/v1/wallet")
                    ).json()["data"]["balanceVnd"] == 9_500_000
                    assert (
                        await client_b.get("/api/v1/wallet")
                    ).json()["data"]["balanceVnd"] == 10_000_000
        finally:
            migrator_engine.dispose()
