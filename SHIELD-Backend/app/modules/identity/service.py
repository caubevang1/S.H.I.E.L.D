from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.config import Settings
from app.core.errors import SafeErrorDetail, ShieldError
from app.modules.audit.models import SecurityEvent
from app.modules.identity.models import AuthSession, DemoSession, SessionUsage, User
from app.modules.identity.security import (
    AuthenticatedSession,
    dummy_verify_secret,
    generate_session_token,
    hash_demo_pin,
    hash_secret,
    hash_session_token,
    verify_secret,
)
from app.modules.identity.seed import seed_demo_session
from app.modules.shared.constants import PIN_MAX_ATTEMPTS, PIN_WINDOW_SECONDS, POLICY_VERSION
from app.modules.transaction.models import ConfirmationRequest, Mandate, TransactionDraft
from app.modules.wallet.models import Wallet

_EMAIL_RE = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,63}$")
_PIN_RE = re.compile(r"^[0-9]{6}$")
_PERMANENT_ANCHOR_EXPIRY = datetime(2099, 12, 31, 0, 0, 0, tzinfo=UTC)

# Shared sandbox account for contest judges (Doc 07 "Tài khoản dùng thử"). Public by design:
# simulated money only, and its password/PIN cannot be changed (TRIAL_ACCOUNT_LOCKED).
TRIAL_ACCOUNT_EMAIL = "user@gmail.com"
TRIAL_ACCOUNT_PASSWORD = "12345678"  # noqa: S105 - published demo credential
TRIAL_ACCOUNT_PIN = "123456"
TRIAL_ACCOUNT_DISPLAY_NAME = "Người dùng thử"


def format_utc_datetime(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def normalize_email(raw: str) -> str:
    return raw.strip().lower()


def validate_email(raw: str) -> str:
    email = normalize_email(raw)
    if not email or len(email) > 120 or not _EMAIL_RE.fullmatch(email):
        raise ShieldError(
            status_code=422,
            code="BUSINESS_VALIDATION_FAILED",
            message="Email không đúng định dạng.",
            details=[SafeErrorDetail(field="email", issue="INVALID_EMAIL")],
        )
    return email


def validate_display_name(raw: str) -> str:
    name = " ".join(raw.strip().split())
    if not (2 <= len(name) <= 80):
        raise ShieldError(
            status_code=422,
            code="BUSINESS_VALIDATION_FAILED",
            message="Tên hiển thị phải từ 2 đến 80 ký tự.",
            details=[SafeErrorDetail(field="displayName", issue="INVALID_LENGTH")],
        )
    return name


def validate_password(raw: str, field: str = "password") -> str:
    if not (8 <= len(raw) <= 128):
        raise ShieldError(
            status_code=422,
            code="BUSINESS_VALIDATION_FAILED",
            message="Mật khẩu phải từ 8 đến 128 ký tự.",
            details=[SafeErrorDetail(field=field, issue="INVALID_LENGTH")],
        )
    return raw


def validate_pin(raw: str, field: str = "pin") -> str:
    if not _PIN_RE.fullmatch(raw):
        raise ShieldError(
            status_code=422,
            code="BUSINESS_VALIDATION_FAILED",
            message="Mã PIN thanh toán phải gồm đúng 6 chữ số.",
            details=[SafeErrorDetail(field=field, issue="INVALID_PIN_FORMAT")],
        )
    return raw


async def authenticate_cookie(
    db: AsyncSession,
    raw_token: str | None,
) -> AuthenticatedSession | None:
    if not raw_token:
        return None
    digest = hash_session_token(raw_token)

    # 1. Check production user auth_sessions first
    auth_row = (
        await db.execute(
            select(
                AuthSession.id,
                AuthSession.status,
                AuthSession.expires_at,
                User.id,
                User.email,
                User.display_name,
                User.account_scope_id,
                User.status,
                DemoSession.status,
            )
            .join(User, User.id == AuthSession.user_id)
            .join(DemoSession, DemoSession.id == User.account_scope_id)
            .where(AuthSession.token_digest == digest)
        )
    ).one_or_none()
    now = await clock.db_clock(db)
    if auth_row is not None:
        await db.rollback()
        (
            auth_session_id,
            auth_status,
            auth_expires_at,
            user_id,
            email,
            display_name,
            account_scope_id,
            user_status,
            scope_status,
        ) = auth_row
        if (
            auth_status != "ACTIVE"
            or auth_expires_at <= now
            or user_status != "ACTIVE"
            or scope_status != "ACTIVE"
        ):
            return None
        return AuthenticatedSession(
            session_id=account_scope_id,
            subject_id=user_id,
            user_id=user_id,
            auth_session_id=auth_session_id,
            email=email,
            display_name=display_name,
        )

    # 2. Fallback to standalone demo_sessions (preserves backwards compatibility for M1-M4 tests)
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


async def _insert_account_records(
    db: AsyncSession,
    *,
    now: datetime,
    user_id: UUID,
    account_scope_id: UUID,
    anchor_digest: bytes,
    email: str,
    display_name: str,
    password_hash: str,
    pin_hash: str,
) -> None:
    """Account anchor + user + seeded wallet, inside the caller's transaction."""
    db.add(
        DemoSession(
            id=account_scope_id,
            subject_id=user_id,
            token_digest=anchor_digest,
            demo_pin_hash=pin_hash,
            status="ACTIVE",
            created_at=now,
            expires_at=_PERMANENT_ANCHOR_EXPIRY,
            revoked_at=None,
        )
    )
    await db.flush()

    db.add(
        User(
            id=user_id,
            email=email,
            display_name=display_name,
            password_hash=password_hash,
            pin_hash=pin_hash,
            account_scope_id=account_scope_id,
            status="ACTIVE",
            created_at=now,
            updated_at=now,
        )
    )
    await db.flush()

    await seed_demo_session(
        db,
        session_id=account_scope_id,
        now=now,
        seed_profile="PRODUCTION_5M",
    )


async def ensure_trial_account(db: AsyncSession) -> bool:
    """Create the shared judge trial account once; return True only if it was created now.

    Goes through the same records as registration (wallet, contacts, bills). No auth
    session is issued: judges log in normally. A concurrent creator wins via the unique
    email constraint and this call then reports False.
    """
    existing = (
        await db.execute(select(User.id).where(User.email == TRIAL_ACCOUNT_EMAIL))
    ).scalar_one_or_none()
    await db.rollback()
    if existing is not None:
        return False

    password_hash, pin_hash = await asyncio.gather(
        asyncio.to_thread(hash_secret, TRIAL_ACCOUNT_PASSWORD),
        asyncio.to_thread(hash_secret, TRIAL_ACCOUNT_PIN),
    )
    _, anchor_digest = generate_session_token()
    try:
        async with db.begin():
            dup = (
                await db.execute(select(User.id).where(User.email == TRIAL_ACCOUNT_EMAIL))
            ).scalar_one_or_none()
            if dup is not None:
                return False
            await _insert_account_records(
                db,
                now=await clock.db_clock(db),
                user_id=uuid4(),
                account_scope_id=uuid4(),
                anchor_digest=anchor_digest,
                email=TRIAL_ACCOUNT_EMAIL,
                display_name=TRIAL_ACCOUNT_DISPLAY_NAME,
                password_hash=password_hash,
                pin_hash=pin_hash,
            )
    except IntegrityError:
        return False
    return True


def _reject_trial_account_change(current_session: AuthenticatedSession, what: str) -> None:
    if (current_session.email or "").strip().lower() == TRIAL_ACCOUNT_EMAIL:
        raise ShieldError(
            status_code=403,
            code="TRIAL_ACCOUNT_LOCKED",
            message=f"Tài khoản dùng thử dùng chung nên không đổi được {what}.",
        )


async def register_user(
    db: AsyncSession,
    *,
    settings: Settings,
    email: str,
    display_name: str,
    password: str,
    pin: str,
) -> tuple[str, datetime, dict[str, Any]]:
    clean_email = validate_email(email)
    clean_name = validate_display_name(display_name)
    clean_password = validate_password(password)
    clean_pin = validate_pin(pin)

    # Pre-check uniqueness before Argon2id hashing
    existing = (
        await db.execute(select(User.id).where(User.email == clean_email))
    ).scalar_one_or_none()
    await db.rollback()
    if existing is not None:
        raise ShieldError(
            status_code=409,
            code="EMAIL_ALREADY_EXISTS",
            message="Email này đã được đăng ký tài khoản.",
            details=[SafeErrorDetail(field="email", issue="ALREADY_EXISTS")],
        )

    password_hash, pin_hash = await asyncio.gather(
        asyncio.to_thread(hash_secret, clean_password),
        asyncio.to_thread(hash_secret, clean_pin),
    )

    user_id = uuid4()
    account_scope_id = uuid4()
    auth_session_id = uuid4()
    _, anchor_digest = generate_session_token()
    raw_token, auth_token_digest = generate_session_token()

    async with db.begin():
        # Re-check uniqueness inside transaction
        dup = (
            await db.execute(select(User.id).where(User.email == clean_email))
        ).scalar_one_or_none()
        if dup is not None:
            raise ShieldError(
                status_code=409,
                code="EMAIL_ALREADY_EXISTS",
                message="Email này đã được đăng ký tài khoản.",
                details=[SafeErrorDetail(field="email", issue="ALREADY_EXISTS")],
            )

        now = await clock.db_clock(db)
        auth_expires_at = now + timedelta(seconds=settings.auth_session_ttl_seconds)

        await _insert_account_records(
            db,
            now=now,
            user_id=user_id,
            account_scope_id=account_scope_id,
            anchor_digest=anchor_digest,
            email=clean_email,
            display_name=clean_name,
            password_hash=password_hash,
            pin_hash=pin_hash,
        )

        db.add(
            AuthSession(
                id=auth_session_id,
                user_id=user_id,
                token_digest=auth_token_digest,
                status="ACTIVE",
                created_at=now,
                expires_at=auth_expires_at,
                revoked_at=None,
            )
        )
        await db.flush()

        user_wallet_id = (
            await db.execute(
                select(Wallet.id).where(
                    Wallet.session_id == account_scope_id,
                    Wallet.kind == "USER",
                )
            )
        ).scalar_one()

    profile = {
        "userId": str(user_id),
        "email": clean_email,
        "displayName": clean_name,
        "walletId": str(user_wallet_id),
        "isRegistered": True,
        "createdAt": format_utc_datetime(now),
    }
    return raw_token, auth_expires_at, profile


async def login_user(
    db: AsyncSession,
    *,
    settings: Settings,
    email: str,
    password: str,
) -> tuple[str, datetime, dict[str, Any]]:
    clean_email = validate_email(email)
    if not password or len(password) > 128:
        raise ShieldError(
            status_code=401,
            code="INVALID_CREDENTIALS",
            message="Email hoặc mật khẩu không chính xác.",
        )

    user = (
        await db.execute(
            select(
                User.id,
                User.account_scope_id,
                User.email,
                User.display_name,
                User.password_hash,
                User.status,
                User.created_at,
            ).where(User.email == clean_email)
        )
    ).one_or_none()
    await db.rollback()

    if user is None or user.status != "ACTIVE":
        await asyncio.to_thread(dummy_verify_secret, password)
        raise ShieldError(
            status_code=401,
            code="INVALID_CREDENTIALS",
            message="Email hoặc mật khẩu không chính xác.",
        )

    valid = await asyncio.to_thread(verify_secret, user.password_hash, password)
    if not valid:
        raise ShieldError(
            status_code=401,
            code="INVALID_CREDENTIALS",
            message="Email hoặc mật khẩu không chính xác.",
        )

    raw_token, auth_token_digest = generate_session_token()
    async with db.begin():
        now = await clock.db_clock(db)
        auth_expires_at = now + timedelta(seconds=settings.auth_session_ttl_seconds)
        db.add(
            AuthSession(
                id=uuid4(),
                user_id=user.id,
                token_digest=auth_token_digest,
                status="ACTIVE",
                created_at=now,
                expires_at=auth_expires_at,
                revoked_at=None,
            )
        )
        user_wallet_id = (
            await db.execute(
                select(Wallet.id).where(
                    Wallet.session_id == user.account_scope_id,
                    Wallet.kind == "USER",
                )
            )
        ).scalar_one()

    profile = {
        "userId": str(user.id),
        "email": user.email,
        "displayName": user.display_name,
        "walletId": str(user_wallet_id),
        "isRegistered": True,
        "createdAt": format_utc_datetime(user.created_at),
    }
    return raw_token, auth_expires_at, profile


async def logout_user(
    db: AsyncSession,
    *,
    current_session: AuthenticatedSession,
) -> None:
    async with db.begin():
        now = await clock.db_clock(db)
        if current_session.auth_session_id is not None:
            auth_row = (
                await db.execute(
                    select(AuthSession)
                    .where(AuthSession.id == current_session.auth_session_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if auth_row is not None and auth_row.status == "ACTIVE":
                auth_row.status = "REVOKED"
                auth_row.revoked_at = now
        else:
            demo_row = (
                await db.execute(
                    select(DemoSession)
                    .where(DemoSession.id == current_session.session_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if demo_row is not None and demo_row.status == "ACTIVE":
                demo_row.status = "REVOKED"
                demo_row.revoked_at = now


async def get_user_profile(
    db: AsyncSession,
    *,
    current_session: AuthenticatedSession,
) -> dict[str, Any]:
    wallet_id = (
        await db.execute(
            select(Wallet.id).where(
                Wallet.session_id == current_session.session_id,
                Wallet.kind == "USER",
            )
        )
    ).scalar_one_or_none()
    if current_session.user_id is not None:
        user = (
            await db.execute(
                select(User.id, User.email, User.display_name, User.created_at)
                .where(User.id == current_session.user_id)
            )
        ).one_or_none()
        await db.rollback()
        if user is None:
            raise ShieldError(
                status_code=401,
                code="AUTH_REQUIRED",
                message="Phiên đăng nhập không hợp lệ.",
            )
        return {
            "userId": str(user.id),
            "email": user.email,
            "displayName": user.display_name,
            "walletId": str(wallet_id) if wallet_id else None,
            "isRegistered": True,
            "createdAt": format_utc_datetime(user.created_at),
        }

    demo_created_at = (
        await db.execute(
            select(DemoSession.created_at).where(DemoSession.id == current_session.session_id)
        )
    ).scalar_one_or_none()
    await db.rollback()
    return {
        "userId": str(current_session.subject_id),
        "email": None,
        "displayName": "Tài khoản khách",
        "walletId": str(wallet_id) if wallet_id else None,
        "isRegistered": False,
        "createdAt": format_utc_datetime(demo_created_at) if demo_created_at else None,
    }


async def change_user_pin(
    db: AsyncSession,
    *,
    current_session: AuthenticatedSession,
    current_pin: str,
    new_pin: str,
) -> None:
    if current_session.user_id is None:
        raise ShieldError(
            status_code=403,
            code="POLICY_DENIED",
            message="Cần đăng nhập tài khoản để đổi mã PIN.",
        )
    _reject_trial_account_change(current_session, "mã PIN")
    validate_pin(current_pin, field="currentPin")
    validate_pin(new_pin, field="newPin")

    async with db.begin():
        usage = (
            await db.execute(
                select(SessionUsage)
                .where(SessionUsage.session_id == current_session.session_id)
                .with_for_update()
            )
        ).scalar_one()
        now = await clock.db_clock(db)
        if (
            usage.pin_window_started_at is None
            or (now - usage.pin_window_started_at).total_seconds() >= PIN_WINDOW_SECONDS
        ):
            usage.pin_window_started_at = now
            usage.pin_attempt_count = 0
        if usage.pin_attempt_count >= PIN_MAX_ATTEMPTS:
            elapsed = int((now - usage.pin_window_started_at).total_seconds())
            retry_after = max(1, PIN_WINDOW_SECONDS - elapsed)
            raise ShieldError(
                status_code=429,
                code="PIN_RATE_LIMITED",
                message="Bạn đã nhập sai PIN quá số lần cho phép. Vui lòng thử lại sau.",
                retry_after=retry_after,
            )
        usage.pin_attempt_count += 1
        usage.updated_at = now
        user_pin_hash = (
            await db.execute(select(User.pin_hash).where(User.id == current_session.user_id))
        ).scalar_one()

    ok = await asyncio.to_thread(verify_secret, user_pin_hash, current_pin)
    if not ok:
        raise ShieldError(
            status_code=403,
            code="DEMO_PIN_INVALID",
            message="Mã PIN hiện tại không chính xác.",
        )

    new_pin_hash = await asyncio.to_thread(hash_secret, new_pin)
    async with db.begin():
        now = await clock.db_clock(db)
        user_row = (
            await db.execute(
                select(User).where(User.id == current_session.user_id).with_for_update()
            )
        ).scalar_one()
        scope_row = (
            await db.execute(
                select(DemoSession)
                .where(DemoSession.id == current_session.session_id)
                .with_for_update()
            )
        ).scalar_one()
        user_row.pin_hash = new_pin_hash
        user_row.updated_at = now
        scope_row.demo_pin_hash = new_pin_hash
        # BR-31: a PIN change invalidates every standing mandate signed under the old PIN.
        from app.modules.transaction.autopay_service import revoke_all_active_for_session

        await revoke_all_active_for_session(
            db, session_id=scope_row.id, now=now, reason="PIN_CHANGED"
        )


async def change_user_password(
    db: AsyncSession,
    *,
    current_session: AuthenticatedSession,
    current_password: str,
    new_password: str,
) -> None:
    if current_session.user_id is None:
        raise ShieldError(
            status_code=403,
            code="POLICY_DENIED",
            message="Cần đăng nhập tài khoản để đổi mật khẩu.",
        )
    _reject_trial_account_change(current_session, "mật khẩu")
    validate_password(new_password, field="newPassword")
    current_hash = (
        await db.execute(select(User.password_hash).where(User.id == current_session.user_id))
    ).scalar_one_or_none()
    await db.rollback()
    if current_hash is None:
        raise ShieldError(
            status_code=401,
            code="AUTH_REQUIRED",
            message="Phiên đăng nhập không hợp lệ.",
        )
    ok = await asyncio.to_thread(verify_secret, current_hash, current_password)
    if not ok:
        raise ShieldError(
            status_code=403,
            code="INVALID_CREDENTIALS",
            message="Mật khẩu hiện tại không chính xác.",
        )
    new_hash = await asyncio.to_thread(hash_secret, new_password)
    async with db.begin():
        now = await clock.db_clock(db)
        user_row = (
            await db.execute(
                select(User).where(User.id == current_session.user_id).with_for_update()
            )
        ).scalar_one()
        user_row.password_hash = new_hash
        user_row.updated_at = now


async def create_session(
    db: AsyncSession,
    *,
    settings: Settings,
    existing_token: str | None,
) -> tuple[str, datetime]:
    if existing_token:
        existing = await authenticate_cookie(db, existing_token)
        if existing is not None:
            raise ShieldError(
                status_code=409,
                code="SESSION_ALREADY_ACTIVE",
                message="Phiên hiện tại vẫn đang hoạt động.",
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
    if current_session.user_id is not None:
        raise ShieldError(
            status_code=403,
            code="POLICY_DENIED",
            message="Tài khoản đã đăng ký không hỗ trợ reset phiên demo.",
        )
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
            raise ShieldError(
                status_code=401,
                code="AUTH_REQUIRED",
                message="Phiên không hợp lệ hoặc đã hết hạn.",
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
