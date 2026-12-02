from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any, cast
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.ext.asyncio import AsyncSession


class SteppableDbClock:
    """Deterministic test clock controlling app.core.clock.db_clock without sleep."""

    def __init__(self) -> None:
        self._offset_seconds: float = 0.0
        self._pinned: datetime | None = None
        self._step_fn: Callable[[int], datetime] | None = None
        self.call_count: int = 0

    def set_offset(self, seconds: float) -> None:
        self._pinned = None
        self._step_fn = None
        self._offset_seconds = seconds

    def pin(self, dt: datetime) -> None:
        self._pinned = dt
        self._step_fn = None

    def unpin(self) -> None:
        self._pinned = None
        self._step_fn = None

    def set_sequence(self, fn: Callable[[int], datetime]) -> None:
        self._pinned = None
        self._step_fn = fn
        self.call_count = 0

    @contextmanager
    def install(self, monkeypatch: pytest.MonkeyPatch) -> Iterator[SteppableDbClock]:
        from app.core import clock

        async def _fake_db_clock(db: AsyncSession) -> datetime:
            self.call_count += 1
            if self._step_fn is not None:
                return self._step_fn(self.call_count)
            if self._pinned is not None:
                return self._pinned
            res: object = (await db.execute(text("SELECT clock_timestamp()"))).scalar_one()
            assert isinstance(res, datetime)
            return res + timedelta(seconds=self._offset_seconds)

        monkeypatch.setattr(clock, "db_clock", _fake_db_clock)
        yield self


def wait_for_pg_lock_waiter(
    migrator_engine: Engine,
    *,
    expected_count: int = 1,
    timeout_s: float = 5.0,
) -> None:
    """Poll pg_locks until shield_runtime has an ungranted (waiting) PG lock."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        with migrator_engine.connect() as conn:
            waiters = int(
                conn.execute(
                    text(
                        """
                        SELECT count(*)
                          FROM pg_locks l
                          JOIN pg_stat_activity a ON a.pid = l.pid
                         WHERE a.usename = 'shield_runtime'
                           AND NOT l.granted
                           AND l.pid <> pg_backend_pid()
                        """
                    )
                ).scalar_one()
            )
            if waiters >= expected_count:
                return
        time.sleep(0.01)
    raise TimeoutError(
        f"Expected >= {expected_count} PostgreSQL lock waiter(s) within {timeout_s}s"
    )


def assert_financial_oracle(migrator_engine: Engine, session_id: UUID | None = None) -> None:
    """Independent PostgreSQL 16 ledger & state oracle (Doc 11 §11.4, DB-05, DB-06)."""
    params: dict[str, object] = {"sid": session_id}

    with migrator_engine.connect() as conn:
        # 1. Wallet balance conservation:
        #    balance_vnd = opening + sum(CREDIT) - sum(DEBIT) + top-ups + P2P received, >= 0.
        #    Top-ups (wallet_topups) and the recipient leg of a P2P transfer
        #    (p2p_incoming_transfers) are, by design, recorded outside ledger_entries
        #    (migration 0004), so they are external inflows the oracle must account for.
        wallet_rows = conn.execute(
            text(
                """
                SELECT w.session_id,
                       w.id,
                       w.kind,
                       w.opening_balance_vnd,
                       w.balance_vnd,
                       COALESCE(
                           SUM(le.amount_vnd) FILTER (WHERE le.direction = 'CREDIT'), 0
                       ) AS credits,
                       COALESCE(
                           SUM(le.amount_vnd) FILTER (WHERE le.direction = 'DEBIT'), 0
                       ) AS debits,
                       COALESCE(MAX(tu.total_vnd), 0) AS topups,
                       COALESCE(MAX(pi.total_vnd), 0) AS p2p_in
                  FROM wallets w
                  LEFT JOIN ledger_entries le
                    ON le.session_id = w.session_id AND le.wallet_id = w.id
                  LEFT JOIN (
                        SELECT session_id, wallet_id, SUM(amount_vnd) AS total_vnd
                          FROM wallet_topups
                         GROUP BY session_id, wallet_id
                  ) tu ON tu.session_id = w.session_id AND tu.wallet_id = w.id
                  LEFT JOIN (
                        SELECT recipient_session_id, recipient_wallet_id,
                               SUM(amount_vnd) AS total_vnd
                          FROM p2p_incoming_transfers
                         GROUP BY recipient_session_id, recipient_wallet_id
                  ) pi ON pi.recipient_session_id = w.session_id
                      AND pi.recipient_wallet_id = w.id
                 WHERE (CAST(:sid AS uuid) IS NULL OR w.session_id = CAST(:sid AS uuid))
                 GROUP BY w.session_id, w.id, w.kind, w.opening_balance_vnd, w.balance_vnd
                """
            ),
            params,
        ).all()

        session_totals: dict[UUID, tuple[int, int]] = {}
        for raw_row in wallet_rows:
            row = cast(tuple[Any, ...], raw_row)
            sid = cast(UUID, row[0])
            wid = cast(UUID, row[1])
            kind = str(row[2])
            opening_i = int(row[3])
            bal_i = int(row[4])
            credits_i = int(row[5])
            debits_i = int(row[6])
            inflow_i = int(row[7]) + int(row[8])
            assert bal_i >= 0, f"Oracle violation: negative wallet balance {wid} ({bal_i})"
            assert bal_i == opening_i + credits_i - debits_i + inflow_i, (
                f"Oracle violation: wallet {wid} ({kind}) balance {bal_i} != "
                f"{opening_i} + {credits_i} - {debits_i} + external inflow {inflow_i}"
            )
            prev_open, prev_cur = session_totals.get(sid, (0, 0))
            session_totals[sid] = (prev_open + opening_i + inflow_i, prev_cur + bal_i)

        # 2. Per-session total VND conservation
        for sid, (tot_open, tot_cur) in session_totals.items():
            assert tot_cur == tot_open, (
                f"Oracle violation: session {sid} total balance {tot_cur} != opening {tot_open}"
            )

        # 3. Every committed tx has 1 DEBIT, 1 CREDIT, 1 receipt, CONSUMED mandate, SUCCEEDED req
        tx_rows = conn.execute(
            text(
                """
                SELECT t.session_id,
                       t.id,
                       t.source_wallet_id,
                       t.destination_wallet_id,
                       t.total_vnd,
                       r.status AS req_status,
                       r.reason_code AS req_reason,
                       m.status AS mandate_status,
                       m.consumed_at,
                       d.status AS draft_status,
                       rec.display_data
                  FROM transactions t
                  JOIN confirmation_requests r
                    ON (r.session_id, r.id) = (t.session_id, t.request_id)
                  JOIN mandates m
                    ON (m.session_id, m.id) = (t.session_id, t.mandate_id)
                  JOIN transaction_drafts d
                    ON (d.session_id, d.id) = (t.session_id, t.draft_id)
                  LEFT JOIN receipts rec
                    ON (rec.session_id, rec.transaction_id) = (t.session_id, t.id)
                 WHERE (CAST(:sid AS uuid) IS NULL OR t.session_id = CAST(:sid AS uuid))
                """
            ),
            params,
        ).all()

        for raw_tx in tx_rows:
            tx_row = cast(tuple[Any, ...], raw_tx)
            tx_sid = cast(UUID, tx_row[0])
            tx_id = cast(UUID, tx_row[1])
            src_w = cast(UUID, tx_row[2])
            dst_w = cast(UUID, tx_row[3])
            total_vnd = int(tx_row[4])
            req_status = tx_row[5]
            req_reason = tx_row[6]
            mandate_status = tx_row[7]
            consumed_at = tx_row[8]
            draft_status = tx_row[9]
            receipt_data = cast(dict[str, Any] | None, tx_row[10])
            assert req_status == "SUCCEEDED" and req_reason is None
            assert mandate_status == "CONSUMED" and consumed_at is not None
            assert draft_status == "SUCCEEDED"
            assert receipt_data is not None
            assert receipt_data.get("transactionId") == str(tx_id)
            assert int(receipt_data.get("totalVnd", -1)) == total_vnd

            raw_entries = conn.execute(
                text(
                    """
                    SELECT direction, wallet_id, amount_vnd
                      FROM ledger_entries
                     WHERE session_id = :sid AND transaction_id = :tid
                    """
                ),
                {"sid": tx_sid, "tid": tx_id},
            ).all()
            entries = [cast(tuple[Any, ...], e) for e in raw_entries]
            assert sorted((str(e[0]), cast(UUID, e[1]), int(e[2])) for e in entries) == sorted([
                ("DEBIT", src_w, total_vnd),
                ("CREDIT", dst_w, total_vnd),
            ]), f"Oracle violation: unbalanced ledger entries for tx {tx_id}: {entries}"
