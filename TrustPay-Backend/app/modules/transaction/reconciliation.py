from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import asdict, dataclass
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import clock
from app.core.config import get_settings
from app.core.database import build_async_engine, build_session_factory
from app.modules.audit.models import SecurityEvent
from app.modules.identity.models import DemoSession
from app.modules.shared.constants import POLICY_VERSION
from app.modules.transaction.models import (
    ConfirmationRequest,
    Mandate,
    Transaction,
    TransactionDraft,
)


@dataclass(slots=True)
class ReconciliationSummary:
    scanned: int = 0
    expired_count: int = 0
    skipped_locked: int = 0
    skipped_not_expired: int = 0
    skipped_has_transaction: int = 0
    skipped_not_pending: int = 0
    dry_run: bool = False


async def reconcile_expired_pending_confirmations(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    limit: int = 100,
    dry_run: bool = False,
) -> ReconciliationSummary:
    """Safely finalize expired PENDING confirmations without ever re-running T2 (Doc 04 §4.3)."""
    summary = ReconciliationSummary(dry_run=dry_run)
    bounded_limit = max(1, min(limit, 1000))

    candidates: list[tuple[UUID, UUID, UUID]] = []
    async with session_factory() as db:
        now_scan = await clock.db_clock(db)
        rows = (
            await db.execute(
                select(
                    ConfirmationRequest.session_id,
                    ConfirmationRequest.id,
                    ConfirmationRequest.draft_id,
                )
                .join(
                    Mandate,
                    (Mandate.session_id == ConfirmationRequest.session_id)
                    & (Mandate.request_id == ConfirmationRequest.id),
                )
                .where(
                    ConfirmationRequest.status == "PENDING",
                    Mandate.status == "ISSUED",
                    Mandate.expires_at <= now_scan,
                )
                .order_by(Mandate.expires_at.asc(), ConfirmationRequest.id.asc())
                .limit(bounded_limit)
            )
        ).all()
        candidates = [(r[0], r[1], r[2]) for r in rows]
        await db.rollback()

    summary.scanned = len(candidates)

    for session_id, request_id, draft_id in candidates:
        try:
            async with session_factory() as db:
                async with db.begin():
                    await db.execute(text("SET LOCAL lock_timeout = '1000ms'"))

                    # Lock order (Doc 04 §4.1) with SKIP LOCKED so active T2 is never blocked.
                    sess = (
                        await db.execute(
                            select(DemoSession)
                            .where(DemoSession.id == session_id)
                            .with_for_update(skip_locked=True)
                        )
                    ).scalar_one_or_none()
                    if sess is None:
                        summary.skipped_locked += 1
                        continue

                    draft = (
                        await db.execute(
                            select(TransactionDraft)
                            .where(
                                TransactionDraft.session_id == session_id,
                                TransactionDraft.id == draft_id,
                            )
                            .with_for_update(skip_locked=True)
                        )
                    ).scalar_one_or_none()
                    if draft is None:
                        summary.skipped_locked += 1
                        continue

                    req = (
                        await db.execute(
                            select(ConfirmationRequest)
                            .where(
                                ConfirmationRequest.session_id == session_id,
                                ConfirmationRequest.id == request_id,
                            )
                            .with_for_update(skip_locked=True)
                        )
                    ).scalar_one_or_none()
                    if req is None:
                        summary.skipped_locked += 1
                        continue

                    mandate = (
                        await db.execute(
                            select(Mandate)
                            .where(
                                Mandate.session_id == session_id,
                                Mandate.request_id == request_id,
                            )
                            .with_for_update(skip_locked=True)
                        )
                    ).scalar_one_or_none()
                    if mandate is None:
                        summary.skipped_locked += 1
                        continue

                    now = await clock.db_clock(db)
                    if req.status != "PENDING":
                        summary.skipped_not_pending += 1
                        continue

                    if mandate.status != "ISSUED" or mandate.expires_at > now:
                        summary.skipped_not_expired += 1
                        continue

                    existing_tx = (
                        await db.execute(
                            select(Transaction.id).where(
                                Transaction.session_id == session_id,
                                Transaction.request_id == request_id,
                            )
                        )
                    ).scalar_one_or_none()
                    if existing_tx is not None:
                        summary.skipped_has_transaction += 1
                        continue

                    if dry_run:
                        summary.expired_count += 1
                        continue

                    mandate.status = "EXPIRED"
                    req.status = "EXPIRED"
                    req.reason_code = "MANDATE_EXPIRED"
                    req.finalized_at = now
                    db.add(
                        SecurityEvent(
                            id=uuid4(),
                            session_id=session_id,
                            correlation_id=draft.correlation_id,
                            source="SYSTEM",
                            action="CONFIRMATION_FINALIZED",
                            decision="BLOCK",
                            reason_code="MANDATE_EXPIRED",
                            policy_version=POLICY_VERSION,
                            snapshot_hash=None,
                            transaction_id=None,
                            safe_metadata={"confirmationStatus": "EXPIRED", "reconciled": True},
                            created_at=now,
                        )
                    )
                    summary.expired_count += 1
        except SQLAlchemyError:
            summary.skipped_locked += 1

    return summary


async def _run_cli(limit: int, dry_run: bool) -> ReconciliationSummary:
    settings = get_settings()
    engine = build_async_engine(settings, use_null_pool=True)
    try:
        factory = build_session_factory(engine)
        return await reconcile_expired_pending_confirmations(
            factory,
            limit=limit,
            dry_run=dry_run,
        )
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="TrustPay internal reconciliation CLI for expired PENDING confirmations."
    )
    parser.add_argument("--limit", type=int, default=100, help="Maximum candidates per run.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect expired PENDING confirmations without updating database state.",
    )
    args = parser.parse_args()
    summary = asyncio.run(_run_cli(limit=args.limit, dry_run=args.dry_run))
    print(json.dumps(asdict(summary), separators=(",", ":")))


if __name__ == "__main__":
    main()
