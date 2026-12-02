from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from app.core import clock
from app.core.config import Settings
from app.main import create_app
from app.modules.agentshield.mandate import parse_idempotency_key_digest
from app.modules.transaction import confirm_service
from app.modules.transaction.reconciliation import reconcile_expired_pending_confirmations
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.pool import NullPool

from tests.integration.financial_oracle import (
    SteppableDbClock,
    assert_financial_oracle,
    wait_for_pg_lock_waiter,
)
from tests.integration.pg_harness import disposable_pg16_database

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
        mandate_hmac_key="m3-concurrency-test-hmac-key-32-bytes!!",
        session_rate_limit_max=100,
    )


async def _create_draft(client: AsyncClient, conv_id: str, text_msg: str) -> str:
    res = await client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        headers=_csrf(),
        json={"text": text_msg},
    )
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["outcome"] == "DRAFT_READY"
    return str(data["draftId"])


def _seed_db05_rows(conn: Connection, *, include_debit: bool, include_credit: bool,
                    include_receipt: bool, credit_amount: int = 500_000,
                    debit_wallet_override: UUID | None = None) -> None:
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
    conn.execute(
        text(
            """
            INSERT INTO demo_sessions
                (id, subject_id, token_digest, demo_pin_hash, status, created_at, expires_at)
            VALUES
                (:sid, :subj, :td, '$argon2id$v=19$m=19456,t=2,p=1$abc$def', 'ACTIVE', :now, :exp)
            """
        ),
        {"sid": sid, "subj": subj, "td": uuid4().bytes + uuid4().bytes, "now": now,
         "exp": now + timedelta(hours=2)},
    )
    conn.execute(
        text(
            """
            INSERT INTO wallets
                (session_id, id, kind, opening_balance_vnd, balance_vnd, version,
                 status, created_at)
            VALUES
                (:sid, :src, 'USER', 1000000, 500000, 1, 'ACTIVE', :now),
                (:sid, :dst, 'PAYEE', 0, 500000, 1, 'ACTIVE', :now)
            """
        ),
        {"sid": sid, "src": src_w, "dst": dst_w, "now": now},
    )
    conn.execute(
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
    conn.execute(
        text(
            """
            INSERT INTO transaction_drafts
                (session_id, id, operation, current_version, status, correlation_id,
                 created_at, expires_at)
            VALUES (:sid, :did, 'TRANSFER', 1, 'SUCCEEDED', :corr, :now, :dexp)
            """
        ),
        {"sid": sid, "did": did, "corr": uuid4(), "now": now,
         "dexp": now + timedelta(minutes=10)},
    )
    conn.execute(
        text(
            """
            INSERT INTO draft_versions
                (session_id, draft_id, version, operation, source_wallet_id,
                 destination_wallet_id, contact_id, contact_version, amount_vnd, fee_vnd,
                 total_vnd, currency, note, snapshot_schema_version, snapshot_data,
                 snapshot_hash, created_at)
            VALUES
                (:sid, :did, 1, 'TRANSFER', :src, :dst, :cid, 1,
                 500000, 0, 500000, 'VND', '', 1, '{}'::jsonb, :sh, :now)
            """
        ),
        {"sid": sid, "did": did, "src": src_w, "dst": dst_w, "cid": cid,
         "sh": b"\x02" * 32, "now": now},
    )
    conn.execute(
        text(
            """
            INSERT INTO confirmation_requests
                (session_id, id, operation, draft_id, draft_version, key_digest,
                 fingerprint, status, reason_code, created_at, finalized_at)
            VALUES (:sid, :rid, 'TRANSFER', :did, 1, :kd, :fp, 'SUCCEEDED', NULL, :now, :now)
            """
        ),
        {"sid": sid, "rid": req_id, "did": did, "kd": uuid4().bytes + uuid4().bytes,
         "fp": b"\x04" * 32, "now": now},
    )
    conn.execute(
        text(
            """
            INSERT INTO mandates
                (session_id, id, request_id, subject_id, nonce, key_id, mac,
                 payload_schema_version, issued_at, expires_at, status, consumed_at)
            VALUES
                (:sid, :mid, :rid, :subj, :nonce, 'k1', :mac, 1, :now, :mexp, 'CONSUMED', :now)
            """
        ),
        {"sid": sid, "mid": mandate_id, "rid": req_id, "subj": subj, "nonce": uuid4(),
         "mac": b"\x05" * 32, "now": now, "mexp": now + timedelta(seconds=120)},
    )
    conn.execute(
        text(
            """
            INSERT INTO transactions
                (session_id, id, request_id, mandate_id, draft_id, draft_version,
                 correlation_id, operation, source_wallet_id, destination_wallet_id,
                 amount_vnd, fee_vnd, total_vnd, currency, committed_at)
            VALUES
                (:sid, :tid, :rid, :mid, :did, 1, :corr, 'TRANSFER',
                 :src, :dst, 500000, 0, 500000, 'VND', :now)
            """
        ),
        {"sid": sid, "tid": tx_id, "rid": req_id, "mid": mandate_id, "did": did,
         "corr": uuid4(), "src": src_w, "dst": dst_w, "now": now},
    )
    if include_debit:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries
                    (session_id, transaction_id, direction, wallet_id, amount_vnd,
                     balance_after_vnd, created_at)
                VALUES (:sid, :tid, 'DEBIT', :w, 500000, 500000, :now)
                """
            ),
            {"sid": sid, "tid": tx_id, "w": debit_wallet_override or src_w, "now": now},
        )
    if include_credit:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries
                    (session_id, transaction_id, direction, wallet_id, amount_vnd,
                     balance_after_vnd, created_at)
                VALUES (:sid, :tid, 'CREDIT', :w, :amt, :amt, :now)
                """
            ),
            {"sid": sid, "tid": tx_id, "w": dst_w, "amt": credit_amount, "now": now},
        )
    if include_receipt:
        conn.execute(
            text(
                """
                INSERT INTO receipts
                    (transaction_id, session_id, receipt_schema_version, issued_at, display_data)
                VALUES (:tid, :sid, 1, :now, '{}'::jsonb)
                """
            ),
            {"tid": tx_id, "sid": sid, "now": now},
        )


async def test_vt07_rollback_between_legs_and_db05_constraints() -> None:
    """VT-07/rollback-between-legs & VT-07/db05-constraints on real PG16."""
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
                    draft_id = await _create_draft(client, conv_id, "Chuyển cho mẹ 500 nghìn")

                    # Inject fault between debit/ledger_entries and receipt insert
                    with migrator_engine.begin() as mconn:
                        mconn.execute(
                            text(
                                """
                                CREATE FUNCTION test_fail_receipt_insert()
                                RETURNS trigger LANGUAGE plpgsql AS $$
                                BEGIN
                                    RAISE EXCEPTION 'injected fault before receipt';
                                END;
                                $$;
                                CREATE TRIGGER trg_test_fail_receipt
                                    BEFORE INSERT ON receipts
                                    FOR EACH ROW EXECUTE FUNCTION test_fail_receipt_insert();
                                """
                            )
                        )
                    try:
                        r_fail = await client.post(
                            f"/api/v1/drafts/{draft_id}/confirm",
                            headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                            json={"expectedVersion": 1, "demoPin": "246810"},
                        )
                        assert r_fail.status_code == 500
                        err = r_fail.json()["error"]
                        assert err["code"] == "TRANSACTION_ROLLED_BACK"
                        assert err["confirmation"]["status"] == "FAILED"
                        assert err["confirmation"]["reasonCode"] == "TRANSACTION_ROLLED_BACK"
                    finally:
                        with migrator_engine.begin() as mconn:
                            mconn.execute(
                                text(
                                    """
                                    DROP TRIGGER IF EXISTS trg_test_fail_receipt ON receipts;
                                    DROP FUNCTION IF EXISTS test_fail_receipt_insert();
                                    """
                                )
                            )

                    assert (await client.get("/api/v1/wallet")).json()["data"][
                        "balanceVnd"
                    ] == 10_000_000
                    assert (await client.get("/api/v1/transactions")).json()["data"]["items"] == []

                    # Direct DB-05 constraint checks on PG16
                    for case_kwargs in (
                        {"include_debit": True, "include_credit": False, "include_receipt": True},
                        {"include_debit": False, "include_credit": True, "include_receipt": True},
                        {
                            "include_debit": True,
                            "include_credit": True,
                            "include_receipt": True,
                            "credit_amount": 400_000,
                        },
                        {"include_debit": True, "include_credit": True, "include_receipt": False},
                    ):
                        with migrator_engine.connect() as mconn:
                            with pytest.raises(SQLAlchemyError):
                                with mconn.begin():
                                    _seed_db05_rows(mconn, **case_kwargs)

                    with migrator_engine.connect() as mconn:
                        with pytest.raises(SQLAlchemyError):
                            with mconn.begin():
                                _seed_db05_rows(
                                    mconn,
                                    include_debit=True,
                                    include_credit=True,
                                    include_receipt=True,
                                    debit_wallet_override=uuid4(),
                                )

                    assert_financial_oracle(migrator_engine)
        finally:
            migrator_engine.dispose()


async def test_vt07_concurrent_same_balance(monkeypatch: pytest.MonkeyPatch) -> None:
    """VT-07/concurrent-same-balance: two 4M drafts racing on 5M balance via barrier."""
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

                    # Reduce balance from 10M to 5M
                    d_5m = await _create_draft(client, conv_id, "Chuyển cho mẹ 5 triệu")
                    assert (
                        await client.post(
                            f"/api/v1/drafts/{d_5m}/confirm",
                            headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                            json={"expectedVersion": 1, "demoPin": "246810"},
                        )
                    ).status_code == 200

                    d_a = await _create_draft(client, conv_id, "Chuyển cho An 4 triệu")
                    d_b = await _create_draft(client, conv_id, "Chuyển cho Bình 4 triệu")

                    barrier = asyncio.Barrier(2)
                    orig_t2 = confirm_service._execute_t2_transfer

                    async def _barrier_t2(*args: Any, **kwargs: Any) -> dict[str, Any]:
                        await asyncio.wait_for(barrier.wait(), timeout=5.0)
                        return await orig_t2(*args, **kwargs)

                    monkeypatch.setattr(confirm_service, "_execute_t2_transfer", _barrier_t2)
                    r1, r2 = await asyncio.gather(
                        client.post(
                            f"/api/v1/drafts/{d_a}/confirm",
                            headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                            json={"expectedVersion": 1, "demoPin": "246810"},
                        ),
                        client.post(
                            f"/api/v1/drafts/{d_b}/confirm",
                            headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                            json={"expectedVersion": 1, "demoPin": "246810"},
                        ),
                    )
                    monkeypatch.setattr(confirm_service, "_execute_t2_transfer", orig_t2)

                    statuses = sorted([r1.status_code, r2.status_code])
                    assert statuses == [200, 422]
                    loser = r1 if r1.status_code == 422 else r2
                    assert loser.json()["error"]["code"] == "INSUFFICIENT_FUNDS"
                    assert (await client.get("/api/v1/wallet")).json()["data"][
                        "balanceVnd"
                    ] == 1_000_000
                    assert_financial_oracle(migrator_engine)
        finally:
            migrator_engine.dispose()


async def test_vt07_confirm_vs_edit_cancel_reset_both_orders(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """VT-07/confirm-vs-{edit,cancel,reset} forcing BOTH winner orders via lock & event barriers."""
    with disposable_pg16_database() as pg_env:
        app = create_app(_settings(pg_env.runtime_async_url), use_null_pool=True)
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)
        try:
            async with app.router.lifespan_context(app):
                transport = ASGITransport(app=app)
                async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
                    orig_t2 = confirm_service._execute_t2_transfer
                    orig_clock = clock.db_clock

                    # --- Order 1: competitor wins between T1 and T2 ---
                    for mode in ("edit", "cancel", "reset"):
                        client.cookies.clear()
                        assert (
                            await client.post("/api/v1/demo/sessions", headers=_csrf())
                        ).status_code == 201
                        conv_id = (
                            await client.post("/api/v1/conversations", headers=_csrf())
                        ).json()["data"]["conversationId"]
                        draft_id = await _create_draft(client, conv_id, "Chuyển cho mẹ 200 nghìn")

                        t1_done = asyncio.Event()
                        allow_t2 = asyncio.Event()

                        async def _paused_t2(
                            *args: Any,
                            _t1: asyncio.Event = t1_done,
                            _go: asyncio.Event = allow_t2,
                            **kwargs: Any,
                        ) -> dict[str, Any]:
                            _t1.set()
                            await asyncio.wait_for(_go.wait(), timeout=5.0)
                            return await orig_t2(*args, **kwargs)

                        monkeypatch.setattr(confirm_service, "_execute_t2_transfer", _paused_t2)
                        conf_task = asyncio.create_task(
                            client.post(
                                f"/api/v1/drafts/{draft_id}/confirm",
                                headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                                json={"expectedVersion": 1, "demoPin": "246810"},
                            )
                        )
                        await asyncio.wait_for(t1_done.wait(), timeout=5.0)

                        if mode == "edit":
                            comp = await client.patch(
                                f"/api/v1/drafts/{draft_id}",
                                headers=_csrf(),
                                json={"expectedVersion": 1, "amountVnd": 300_000},
                            )
                            assert comp.status_code == 200
                        elif mode == "cancel":
                            comp = await client.post(
                                f"/api/v1/drafts/{draft_id}/cancel",
                                headers=_csrf(),
                                json={"expectedVersion": 1},
                            )
                            assert comp.status_code == 200
                        else:
                            comp = await client.post("/api/v1/demo/reset", headers=_csrf())
                            assert comp.status_code == 200

                        allow_t2.set()
                        conf_res = await conf_task
                        monkeypatch.setattr(confirm_service, "_execute_t2_transfer", orig_t2)

                        if mode == "edit":
                            assert conf_res.status_code == 409
                            assert conf_res.json()["error"]["code"] == "SNAPSHOT_CHANGED"
                        elif mode == "cancel":
                            assert conf_res.status_code == 409
                            assert conf_res.json()["error"]["code"] == "CONFIRMATION_CANCELLED"
                        else:
                            assert conf_res.status_code == 401
                            assert conf_res.json()["error"]["code"] == "AUTH_REQUIRED"

                        assert (await client.get("/api/v1/wallet")).json()["data"][
                            "balanceVnd"
                        ] == 10_000_000

                    # --- Order 2: T2 locks §4.1 rows first; competitor blocks on PG lock ---
                    for mode in ("edit", "cancel", "reset"):
                        client.cookies.clear()
                        assert (
                            await client.post("/api/v1/demo/sessions", headers=_csrf())
                        ).status_code == 201
                        conv_id = (
                            await client.post("/api/v1/conversations", headers=_csrf())
                        ).json()["data"]["conversationId"]
                        draft_id = await _create_draft(client, conv_id, "Chuyển cho mẹ 200 nghìn")

                        t2_locked = asyncio.Event()
                        release_t2 = asyncio.Event()
                        clock_calls = 0

                        async def _locking_clock(
                            db: AsyncSession,
                            _locked: asyncio.Event = t2_locked,
                            _release: asyncio.Event = release_t2,
                        ) -> datetime:
                            nonlocal clock_calls
                            clock_calls += 1
                            # Call 4 is post-lock clock read inside _execute_t2_transfer
                            if clock_calls == 4:
                                _locked.set()
                                await asyncio.wait_for(_release.wait(), timeout=5.0)
                            return await orig_clock(db)

                        monkeypatch.setattr(clock, "db_clock", _locking_clock)
                        conf_task = asyncio.create_task(
                            client.post(
                                f"/api/v1/drafts/{draft_id}/confirm",
                                headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                                json={"expectedVersion": 1, "demoPin": "246810"},
                            )
                        )
                        await asyncio.wait_for(t2_locked.wait(), timeout=5.0)

                        if mode == "edit":
                            comp_task = asyncio.create_task(
                                client.patch(
                                    f"/api/v1/drafts/{draft_id}",
                                    headers=_csrf(),
                                    json={"expectedVersion": 1, "amountVnd": 300_000},
                                )
                            )
                        elif mode == "cancel":
                            comp_task = asyncio.create_task(
                                client.post(
                                    f"/api/v1/drafts/{draft_id}/cancel",
                                    headers=_csrf(),
                                    json={"expectedVersion": 1},
                                )
                            )
                        else:
                            comp_task = asyncio.create_task(
                                client.post("/api/v1/demo/reset", headers=_csrf())
                            )

                        # Wait until PG16 confirms competitor is genuinely blocked on T2's row lock
                        await asyncio.to_thread(wait_for_pg_lock_waiter, migrator_engine)

                        release_t2.set()
                        conf_res, comp_res = await asyncio.gather(conf_task, comp_task)
                        monkeypatch.setattr(clock, "db_clock", orig_clock)

                        assert conf_res.status_code == 200
                        tx_id = conf_res.json()["data"]["transactionId"]

                        if mode in ("edit", "cancel"):
                            assert comp_res.status_code == 409
                            assert comp_res.json()["error"]["code"] == "DRAFT_ALREADY_SUCCEEDED"
                            assert (await client.get("/api/v1/wallet")).json()["data"][
                                "balanceVnd"
                            ] == 9_800_000
                        else:
                            assert comp_res.status_code == 200
                            assert (await client.get("/api/v1/wallet")).json()["data"][
                                "balanceVnd"
                            ] == 10_000_000
                            with migrator_engine.connect() as mconn:
                                cnt = int(
                                    mconn.execute(
                                        text(
                                            "SELECT count(*) FROM receipts "
                                            "WHERE transaction_id = :t"
                                        ),
                                        {"t": UUID(tx_id)},
                                    ).scalar_one()
                                )
                                assert cnt == 1

                    assert_financial_oracle(migrator_engine)
        finally:
            migrator_engine.dispose()


async def test_vt07_lock_wait_ttl_recheck(monkeypatch: pytest.MonkeyPatch) -> None:
    """VT-07/lock-wait-ttl-recheck: mandate expires while T2 waits on wallet row lock."""
    clock_ctl = SteppableDbClock()
    with clock_ctl.install(monkeypatch), disposable_pg16_database() as pg_env:
        app = create_app(_settings(pg_env.runtime_async_url), use_null_pool=True)
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)
        try:
            async with app.router.lifespan_context(app):
                transport = ASGITransport(app=app)
                async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
                    t0 = datetime(2026, 11, 27, 15, 0, 0, tzinfo=UTC)
                    clock_ctl.pin(t0)

                    assert (
                        await client.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    conv_id = (
                        await client.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]
                    draft_id = await _create_draft(client, conv_id, "Chuyển cho mẹ 100 nghìn")

                    # External PG connection holds row lock on USER wallet while T2 tries to lock it
                    holder_conn = migrator_engine.connect()
                    holder_tx = holder_conn.begin()
                    try:
                        holder_conn.execute(
                            text("SELECT id FROM wallets WHERE kind = 'USER' FOR UPDATE")
                        ).all()

                        conf_task = asyncio.create_task(
                            client.post(
                                f"/api/v1/drafts/{draft_id}/confirm",
                                headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                                json={"expectedVersion": 1, "demoPin": "246810"},
                            )
                        )
                        # T1 has committed at t0; T2 is now blocked waiting on wallet lock
                        await asyncio.to_thread(wait_for_pg_lock_waiter, migrator_engine)

                        # Advance server clock beyond mandate 120s TTL BEFORE releasing wallet lock
                        clock_ctl.pin(t0 + timedelta(seconds=125))
                    finally:
                        holder_tx.rollback()
                        holder_conn.close()

                    res = await conf_task
                    assert res.status_code == 409
                    err = res.json()["error"]
                    assert err["code"] == "MANDATE_EXPIRED"
                    assert err["confirmation"]["status"] == "EXPIRED"
                    assert err["confirmation"]["reasonCode"] == "MANDATE_EXPIRED"
                    assert (await client.get("/api/v1/wallet")).json()["data"][
                        "balanceVnd"
                    ] == 10_000_000
                    assert_financial_oracle(migrator_engine)
        finally:
            migrator_engine.dispose()


async def test_vt07_concurrent_same_key_and_diff_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """VT-07/concurrent-same-key & VT-07/concurrent-diff-key."""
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

                    # 1. Same Idempotency-Key concurrent race -> at most 1 debit & 1 receipt
                    d1 = await _create_draft(client, conv_id, "Chuyển cho mẹ 100 nghìn")
                    shared_key = str(uuid4())
                    barrier = asyncio.Barrier(2)
                    orig_t1 = confirm_service._register_t1

                    async def _barrier_t1(*args: Any, **kwargs: Any) -> Any:
                        await asyncio.wait_for(barrier.wait(), timeout=5.0)
                        return await orig_t1(*args, **kwargs)

                    monkeypatch.setattr(confirm_service, "_register_t1", _barrier_t1)
                    r1, r2 = await asyncio.gather(
                        client.post(
                            f"/api/v1/drafts/{d1}/confirm",
                            headers={**_csrf(), "Idempotency-Key": shared_key},
                            json={"expectedVersion": 1, "demoPin": "246810"},
                        ),
                        client.post(
                            f"/api/v1/drafts/{d1}/confirm",
                            headers={**_csrf(), "Idempotency-Key": shared_key},
                            json={"expectedVersion": 1, "demoPin": "246810"},
                        ),
                    )
                    monkeypatch.setattr(confirm_service, "_register_t1", orig_t1)
                    assert {r1.status_code, r2.status_code} <= {200, 202}
                    assert (await client.get("/api/v1/wallet")).json()["data"][
                        "balanceVnd"
                    ] == 9_900_000

                    # 2. Different key while first is PENDING -> 409 DRAFT_CONFIRMATION_PENDING
                    d2 = await _create_draft(client, conv_id, "Chuyển cho An 100 nghìn")
                    t1_done = asyncio.Event()
                    allow_t2 = asyncio.Event()
                    orig_t2 = confirm_service._execute_t2_transfer

                    async def _paused_t2(*args: Any, **kwargs: Any) -> dict[str, Any]:
                        t1_done.set()
                        await asyncio.wait_for(allow_t2.wait(), timeout=5.0)
                        return await orig_t2(*args, **kwargs)

                    monkeypatch.setattr(confirm_service, "_execute_t2_transfer", _paused_t2)
                    first_task = asyncio.create_task(
                        client.post(
                            f"/api/v1/drafts/{d2}/confirm",
                            headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                            json={"expectedVersion": 1, "demoPin": "246810"},
                        )
                    )
                    await asyncio.wait_for(t1_done.wait(), timeout=5.0)

                    r_diff_pending = await client.post(
                        f"/api/v1/drafts/{d2}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_diff_pending.status_code == 409
                    assert r_diff_pending.json()["error"]["code"] == "DRAFT_CONFIRMATION_PENDING"

                    allow_t2.set()
                    r_first = await first_task
                    monkeypatch.setattr(confirm_service, "_execute_t2_transfer", orig_t2)
                    assert r_first.status_code == 200

                    # Different key after SUCCEEDED -> 409 DRAFT_ALREADY_SUCCEEDED
                    r_diff_done = await client.post(
                        f"/api/v1/drafts/{d2}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_diff_done.status_code == 409
                    assert r_diff_done.json()["error"]["code"] == "DRAFT_ALREADY_SUCCEEDED"
                    assert_financial_oracle(migrator_engine)
        finally:
            migrator_engine.dispose()


async def test_vt09_idempotency_crash_recovery_reconciliation_and_t3_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """VT-09/*: Idempotency replay/conflict, T1 crash + reconciliation, T2 + T3 safety."""
    clock_ctl = SteppableDbClock()
    with clock_ctl.install(monkeypatch), disposable_pg16_database() as pg_env:
        app = create_app(_settings(pg_env.runtime_async_url), use_null_pool=True)
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)
        try:
            async with app.router.lifespan_context(app):
                transport = ASGITransport(app=app)
                async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
                    t0 = datetime(2026, 11, 27, 16, 0, 0, tzinfo=UTC)
                    clock_ctl.pin(t0)

                    assert (
                        await client.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    conv_id = (
                        await client.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]

                    # 1. Replay same key after version bump & expiry -> original v1 receipt
                    d1 = await _create_draft(client, conv_id, "Chuyển cho mẹ 100 nghìn")
                    key1 = str(uuid4())
                    r_ok = await client.post(
                        f"/api/v1/drafts/{d1}/confirm",
                        headers={**_csrf(), "Idempotency-Key": key1},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_ok.status_code == 200
                    tx1 = r_ok.json()["data"]["transactionId"]

                    # Different draftId with key1 -> 409 IDEMPOTENCY_CONFLICT
                    d2 = await _create_draft(client, conv_id, "Chuyển cho An 100 nghìn")
                    r_conflict_draft = await client.post(
                        f"/api/v1/drafts/{d2}/confirm",
                        headers={**_csrf(), "Idempotency-Key": key1},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_conflict_draft.status_code == 409
                    assert r_conflict_draft.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

                    # Patch d2 v1 -> v2, test key2 conflict after version change
                    assert (
                        await client.patch(
                            f"/api/v1/drafts/{d2}",
                            headers=_csrf(),
                            json={"expectedVersion": 1, "amountVnd": 120_000},
                        )
                    ).status_code == 200
                    key2 = str(uuid4())
                    assert (
                        await client.post(
                            f"/api/v1/drafts/{d2}/confirm",
                            headers={**_csrf(), "Idempotency-Key": key2},
                            json={"expectedVersion": 2, "demoPin": "246810"},
                        )
                    ).status_code == 200

                    # Same key2 with different expectedVersion -> 409 IDEMPOTENCY_CONFLICT
                    r_conflict_ver = await client.post(
                        f"/api/v1/drafts/{d2}/confirm",
                        headers={**_csrf(), "Idempotency-Key": key2},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_conflict_ver.status_code == 409
                    assert r_conflict_ver.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

                    # Advance past draft TTL -> replay key1 still returns original v1 receipt
                    clock_ctl.pin(t0 + timedelta(minutes=25))
                    r_replay_exp = await client.post(
                        f"/api/v1/drafts/{d1}/confirm",
                        headers={**_csrf(), "Idempotency-Key": key1},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert r_replay_exp.status_code == 200
                    assert r_replay_exp.json()["data"]["transactionId"] == tx1

                    # 2. Crash after T1 (PENDING): GET status, replay 202, reconciliation CLI
                    d_crash = await _create_draft(client, conv_id, "Chuyển cho Bình 150 nghìn")
                    with migrator_engine.connect() as mconn:
                        sess_row = mconn.execute(
                            text("SELECT id, subject_id, demo_pin_hash FROM demo_sessions LIMIT 1")
                        ).one()
                    crash_key = str(uuid4())
                    t1_req_id, _ = await confirm_service._register_t1(
                        app.state.session_factory,
                        settings=app.state.settings,
                        session_id=sess_row[0],
                        expected_subject_id=sess_row[1],
                        expected_pin_hash=sess_row[2],
                        draft_id=UUID(d_crash),
                        expected_version=1,
                        key_digest=parse_idempotency_key_digest(crash_key),
                    )
                    assert t1_req_id is not None

                    # GET /confirmations/status returns 200 PENDING and performs 0 DB mutations
                    r_st_pend = await client.get(
                        "/api/v1/confirmations/status?operation=TRANSFER",
                        headers={"Idempotency-Key": crash_key},
                    )
                    assert r_st_pend.status_code == 200
                    assert r_st_pend.json()["data"]["status"] == "PENDING"

                    # Replay POST /confirm returns 202 PENDING without calling T2
                    t2_called = False
                    orig_t2 = confirm_service._execute_t2_transfer

                    async def _forbid_t2(*args: Any, **kwargs: Any) -> dict[str, Any]:
                        nonlocal t2_called
                        t2_called = True
                        raise AssertionError("_execute_t2_transfer must not run on PENDING replay")

                    monkeypatch.setattr(confirm_service, "_execute_t2_transfer", _forbid_t2)
                    r_rep_pend = await client.post(
                        f"/api/v1/drafts/{d_crash}/confirm",
                        headers={**_csrf(), "Idempotency-Key": crash_key},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    monkeypatch.setattr(confirm_service, "_execute_t2_transfer", orig_t2)
                    assert r_rep_pend.status_code == 202
                    assert r_rep_pend.json()["data"]["status"] == "PENDING"
                    assert not t2_called

                    # Reconciliation BEFORE 120s leaves PENDING untouched
                    clock_ctl.pin(t0 + timedelta(minutes=25, seconds=60))
                    rec_early = await reconcile_expired_pending_confirmations(
                        app.state.session_factory
                    )
                    assert rec_early.expired_count == 0
                    assert (
                        await client.get(
                            "/api/v1/confirmations/status?operation=TRANSFER",
                            headers={"Idempotency-Key": crash_key},
                        )
                    ).json()["data"]["status"] == "PENDING"

                    # Reconciliation AFTER 120s finalizes EXPIRED / MANDATE_EXPIRED
                    clock_ctl.pin(t0 + timedelta(minutes=25, seconds=125))
                    rec_due = await reconcile_expired_pending_confirmations(
                        app.state.session_factory
                    )
                    assert rec_due.expired_count == 1
                    st_after = (
                        await client.get(
                            "/api/v1/confirmations/status?operation=TRANSFER",
                            headers={"Idempotency-Key": crash_key},
                        )
                    ).json()["data"]
                    assert st_after["status"] == "EXPIRED"
                    assert st_after["reasonCode"] == "MANDATE_EXPIRED"

                    # 3. Calling _finalize_t3_failure after T2 commit MUST NOT overwrite SUCCEEDED
                    with migrator_engine.connect() as mconn:
                        req_ok_id: UUID = mconn.execute(
                            text("SELECT request_id FROM transactions WHERE id = :tid"),
                            {"tid": UUID(tx1)},
                        ).scalar_one()
                    t3_res = await confirm_service._finalize_t3_failure(
                        app.state.session_factory,
                        session_id=sess_row[0],
                        draft_id=UUID(d1),
                        request_id=req_ok_id,
                        reason_code="TRANSACTION_ROLLED_BACK",
                    )
                    assert t3_res["status"] == "SUCCEEDED"
                    assert t3_res["transactionId"] == tx1

                    # 4. DB failure during T3 -> 503 CONFIRMATION_OUTCOME_UNAVAILABLE
                    d_t3_err = await _create_draft(client, conv_id, "Chuyển cho mẹ 5 triệu")
                    orig_t3 = confirm_service._finalize_t3_failure

                    async def _failing_t3(*args: Any, **kwargs: Any) -> dict[str, Any]:
                        raise OperationalError("UPDATE", {}, RuntimeError("t3 db down"))

                    # First reduce wallet balance to 4,780,000 so 5,000,000 triggers rejection
                    assert (
                        await client.post(
                            f"/api/v1/drafts/{d_t3_err}/confirm",
                            headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                            json={"expectedVersion": 1, "demoPin": "246810"},
                        )
                    ).status_code == 200
                    # Now balance is 4,780,000; 5,000,000 will reject with INSUFFICIENT_FUNDS
                    d_t3_fail = await _create_draft(client, conv_id, "Chuyển cho mẹ 5 triệu")
                    monkeypatch.setattr(confirm_service, "_finalize_t3_failure", _failing_t3)
                    r_t3_err = await client.post(
                        f"/api/v1/drafts/{d_t3_fail}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    monkeypatch.setattr(confirm_service, "_finalize_t3_failure", orig_t3)
                    assert r_t3_err.status_code == 503
                    err_obj = r_t3_err.json()["error"]
                    assert err_obj["code"] == "CONFIRMATION_OUTCOME_UNAVAILABLE"
                    assert "confirmation" not in err_obj

                    assert_financial_oracle(migrator_engine)
        finally:
            migrator_engine.dispose()


async def test_vt10_receipt_authority_and_runtime_immutability(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """VT-10/*: GET /transactions shows only SUCCEEDED; runtime blocked UPDATE/DELETE/TRUNCATE."""
    clock_ctl = SteppableDbClock()
    with clock_ctl.install(monkeypatch), disposable_pg16_database() as pg_env:
        app = create_app(_settings(pg_env.runtime_async_url), use_null_pool=True)
        runtime_engine = create_engine(pg_env.runtime_sync_url, poolclass=NullPool)
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)
        try:
            async with app.router.lifespan_context(app):
                transport = ASGITransport(app=app)
                async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
                    t0 = datetime(2026, 11, 27, 17, 0, 0, tzinfo=UTC)
                    clock_ctl.pin(t0)

                    assert (
                        await client.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    conv_id = (
                        await client.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]

                    # 1 SUCCEEDED (5M)
                    d_ok = await _create_draft(client, conv_id, "Chuyển cho mẹ 5 triệu")
                    assert (
                        await client.post(
                            f"/api/v1/drafts/{d_ok}/confirm",
                            headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                            json={"expectedVersion": 1, "demoPin": "246810"},
                        )
                    ).status_code == 200

                    # 1 REJECTED (confirm 100k first, leaving 4.9M so 5M hits INSUFFICIENT_FUNDS)
                    d_100k = await _create_draft(client, conv_id, "Chuyển cho An 100 nghìn")
                    assert (
                        await client.post(
                            f"/api/v1/drafts/{d_100k}/confirm",
                            headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                            json={"expectedVersion": 1, "demoPin": "246810"},
                        )
                    ).status_code == 200
                    d_rej = await _create_draft(client, conv_id, "Chuyển cho An 5 triệu")
                    assert (
                        await client.post(
                            f"/api/v1/drafts/{d_rej}/confirm",
                            headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                            json={"expectedVersion": 1, "demoPin": "246810"},
                        )
                    ).status_code == 422

                    # 1 CANCELLED draft + 1 EXPIRED draft + 1 PENDING confirmation
                    d_can = await _create_draft(client, conv_id, "Chuyển cho Bình 50 nghìn")
                    assert (
                        await client.post(
                            f"/api/v1/drafts/{d_can}/cancel",
                            headers=_csrf(),
                            json={"expectedVersion": 1},
                        )
                    ).status_code == 200

                    d_exp = await _create_draft(client, conv_id, "Chuyển cho Bình 50 nghìn")
                    d_pend = await _create_draft(client, conv_id, "Chuyển cho Bình 50 nghìn")
                    with migrator_engine.connect() as mconn:
                        sess_row = mconn.execute(
                            text("SELECT id, subject_id, demo_pin_hash FROM demo_sessions LIMIT 1")
                        ).one()
                    await confirm_service._register_t1(
                        app.state.session_factory,
                        settings=app.state.settings,
                        session_id=sess_row[0],
                        expected_subject_id=sess_row[1],
                        expected_pin_hash=sess_row[2],
                        draft_id=UUID(d_pend),
                        expected_version=1,
                        key_digest=parse_idempotency_key_digest(str(uuid4())),
                    )

                    clock_ctl.pin(t0 + timedelta(minutes=11))
                    assert (await client.get(f"/api/v1/drafts/{d_exp}")).json()["data"][
                        "status"
                    ] == "EXPIRED"

                    # GET /transactions only contains the 2 SUCCEEDED transactions
                    txs = (await client.get("/api/v1/transactions")).json()["data"]["items"]
                    assert len(txs) == 2
                    assert all(t["status"] == "SUCCEEDED" for t in txs)

            # trustpay_runtime denied UPDATE / DELETE / TRUNCATE on all 6 immutable tables
            immutable_statements = (
                "UPDATE draft_versions SET amount_vnd = 1",
                "DELETE FROM draft_versions",
                "TRUNCATE TABLE draft_versions",
                "UPDATE transactions SET amount_vnd = 1",
                "DELETE FROM transactions",
                "TRUNCATE TABLE transactions",
                "UPDATE ledger_entries SET amount_vnd = 1",
                "DELETE FROM ledger_entries",
                "TRUNCATE TABLE ledger_entries",
                "UPDATE receipts SET display_data = '{}'::jsonb",
                "DELETE FROM receipts",
                "TRUNCATE TABLE receipts",
                "UPDATE security_events SET reason_code = 'TAMPER'",
                "DELETE FROM security_events",
                "TRUNCATE TABLE security_events",
                "UPDATE messages SET content_redacted = 'TAMPER'",
                "DELETE FROM messages",
                "TRUNCATE TABLE messages",
            )
            with runtime_engine.connect() as rconn:
                for stmt in immutable_statements:
                    with pytest.raises(SQLAlchemyError):
                        rconn.execute(text(stmt))
                    rconn.rollback()

            assert_financial_oracle(migrator_engine)
        finally:
            runtime_engine.dispose()
            migrator_engine.dispose()
