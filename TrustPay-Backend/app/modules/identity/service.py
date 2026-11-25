from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.config import Settings
from app.core.errors import TrustPayError
from app.modules.audit.models import SecurityEvent
from app.modules.identity.models import DemoSession
from app.modules.identity.security import (
    AuthenticatedSession,
    generate_session_token,
    hash_demo_pin,
    hash_session_token,
)
from app.modules.identity.seed import seed_demo_session
from app.modules.shared.constants import POLICY_VERSION
from app.modules.transaction.models import ConfirmationRequest, Mandate, TransactionDraft


def format_utc_datetime(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


async def authenticate_cookie(
    db: AsyncSession,
    raw_token: str | None,
) -> AuthenticatedSession | None:
    if not raw_token:
        return None
    digest = hash_session_token(raw_token)
    stmt = select(
        DemoSession.id,
        DemoSession.subject_id,
        DemoSession.status,
        DemoSession.expires_at,
    ).where(DemoSession.token_digest == digest)
    row = (await db.execute(stmt)).one_or_none()
    now = await clock.db_clock(db)
    await db.rollback()
    if row is None:
        return None
    session_id, subject_id, status, expires_at = row
    if status != "ACTIVE" or expires_at <= now:
        return None
    return AuthenticatedSession(session_id=session_id, subject_id=subject_id)


async def create_session(
    db: AsyncSession,
    *,
    settings: Settings,
    existing_token: str | None,
) -> tuple[str, datetime]:
    if existing_token:
        existing = await authenticate_cookie(db, existing_token)
        if existing is not None:
            raise TrustPayError(
                status_code=409,
                code="SESSION_ALREADY_ACTIVE",
                message="Phiên demo hiện tại vẫn đang hoạt động.",
            )

    session_id = uuid4()
    subject_id = uuid4()
    raw_token, token_digest = generate_session_token()
    pin_hash = hash_demo_pin(settings.demo_pin)

    async with db.begin():
        now = await clock.db_clock(db)
        expires_at = now + timedelta(seconds=settings.session_ttl_seconds)
        db.add(
            DemoSession(
                id=session_id,
                subject_id=subject_id,
                token_digest=token_digest,
                demo_pin_hash=pin_hash,
                status="ACTIVE",
                created_at=now,
                expires_at=expires_at,
                revoked_at=None,
            )
        )
        await db.flush()
        await seed_demo_session(
            db,
            session_id=session_id,
            now=now,
            seed_profile=settings.seed_profile,
        )

    return raw_token, expires_at


async def reset_session(
    db: AsyncSession,
    *,
    settings: Settings,
    current_session: AuthenticatedSession,
) -> tuple[str, datetime]:
    new_session_id = uuid4()
    new_subject_id = uuid4()
    raw_token, token_digest = generate_session_token()
    pin_hash = hash_demo_pin(settings.demo_pin)

    async with db.begin():
        # §4.1 lock order: demo_sessions -> transaction_drafts -> confirmation_requests -> mandates
        old_row = (
            await db.execute(
                select(DemoSession)
                .where(DemoSession.id == current_session.session_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        now = await clock.db_clock(db)
        if old_row is None or old_row.status != "ACTIVE" or old_row.expires_at <= now:
            raise TrustPayError(
                status_code=401,
                code="AUTH_REQUIRED",
                message="Phiên demo không hợp lệ hoặc đã hết hạn.",
            )
        old_row.status = "REVOKED"
        old_row.revoked_at = now

        drafts = (
            await db.execute(
                select(TransactionDraft)
                .where(TransactionDraft.session_id == current_session.session_id)
                .order_by(TransactionDraft.id.asc())
                .with_for_update()
            )
        ).scalars().all()
        draft_corr_map = {d.id: d.correlation_id for d in drafts}
        for d in drafts:
            if d.status == "AWAITING_CONFIRMATION":
                d.status = "CANCELLED"

        pending_reqs = (
            await db.execute(
                select(ConfirmationRequest)
                .where(
                    ConfirmationRequest.session_id == current_session.session_id,
                    ConfirmationRequest.status == "PENDING",
                )
                .order_by(ConfirmationRequest.id.asc())
                .with_for_update()
            )
        ).scalars().all()
        for req in pending_reqs:
            req.status = "CANCELLED"
            req.reason_code = "CONFIRMATION_CANCELLED"
            req.finalized_at = now
            corr_id = draft_corr_map.get(req.draft_id, req.id)
            db.add(
                SecurityEvent(
                    id=uuid4(),
                    session_id=current_session.session_id,
                    correlation_id=corr_id,
                    source="AGENT_SHIELD",
                    action="CONFIRMATION_FINALIZED",
                    decision="BLOCK",
                    reason_code="CONFIRMATION_CANCELLED",
                    policy_version=POLICY_VERSION,
                    snapshot_hash=None,
                    transaction_id=None,
                    safe_metadata={"confirmationStatus": "CANCELLED", "reason": "SESSION_RESET"},
                    created_at=now,
                )
            )

        issued_mandates = (
            await db.execute(
                select(Mandate)
                .where(
                    Mandate.session_id == current_session.session_id,
                    Mandate.status == "ISSUED",
                )
                .order_by(Mandate.id.asc())
                .with_for_update()
            )
        ).scalars().all()
        for mandate in issued_mandates:
            mandate.status = "REVOKED"

        expires_at = now + timedelta(seconds=settings.session_ttl_seconds)
        db.add(
            DemoSession(
                id=new_session_id,
                subject_id=new_subject_id,
                token_digest=token_digest,
                demo_pin_hash=pin_hash,
                status="ACTIVE",
                created_at=now,
                expires_at=expires_at,
                revoked_at=None,
            )
        )
        await db.flush()
        await seed_demo_session(
            db,
            session_id=new_session_id,
            now=now,
            seed_profile=settings.seed_profile,
        )

    return raw_token, expires_at
