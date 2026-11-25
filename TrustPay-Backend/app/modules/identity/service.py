from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import TrustPayError
from app.modules.identity.models import DemoSession
from app.modules.identity.security import (
    AuthenticatedSession,
    generate_session_token,
    hash_demo_pin,
    hash_session_token,
)
from app.modules.identity.seed import seed_demo_session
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
    now = datetime.now(UTC)
    stmt = select(
        DemoSession.id,
        DemoSession.subject_id,
        DemoSession.status,
        DemoSession.expires_at,
    ).where(DemoSession.token_digest == digest)
    row = (await db.execute(stmt)).one_or_none()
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

    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=settings.session_ttl_seconds)
    session_id = uuid4()
    subject_id = uuid4()
    raw_token, token_digest = generate_session_token()
    pin_hash = hash_demo_pin(settings.demo_pin)

    async with db.begin():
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
        await seed_demo_session(db, session_id=session_id, now=now)

    return raw_token, expires_at


async def reset_session(
    db: AsyncSession,
    *,
    settings: Settings,
    current_session: AuthenticatedSession,
) -> tuple[str, datetime]:
    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=settings.session_ttl_seconds)
    new_session_id = uuid4()
    new_subject_id = uuid4()
    raw_token, token_digest = generate_session_token()
    pin_hash = hash_demo_pin(settings.demo_pin)

    async with db.begin():
        stmt = (
            select(DemoSession)
            .where(DemoSession.id == current_session.session_id)
            .with_for_update()
        )
        old_row = (await db.execute(stmt)).scalar_one_or_none()
        if old_row is None or old_row.status != "ACTIVE" or old_row.expires_at <= now:
            raise TrustPayError(
                status_code=401,
                code="AUTH_REQUIRED",
                message="Phiên demo không hợp lệ hoặc đã hết hạn.",
            )
        old_row.status = "REVOKED"
        old_row.revoked_at = now

        await db.execute(
            update(Mandate)
            .where(Mandate.session_id == current_session.session_id, Mandate.status == "ISSUED")
            .values(status="REVOKED")
        )
        await db.execute(
            update(ConfirmationRequest)
            .where(
                ConfirmationRequest.session_id == current_session.session_id,
                ConfirmationRequest.status == "PENDING",
            )
            .values(
                status="CANCELLED",
                reason_code="CONFIRMATION_CANCELLED",
                finalized_at=now,
            )
        )
        await db.execute(
            update(TransactionDraft)
            .where(
                TransactionDraft.session_id == current_session.session_id,
                TransactionDraft.status == "AWAITING_CONFIRMATION",
            )
            .values(status="CANCELLED")
        )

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
        await seed_demo_session(db, session_id=new_session_id, now=now)

    return raw_token, expires_at
