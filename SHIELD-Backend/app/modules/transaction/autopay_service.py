"""Tiered Autonomy · standing mandates for electricity bill auto-pay (BR-31, Doc 10 §10.6.4).

- Creation and revocation are user actions (Trusted UI + demo PIN), never agent actions.
- Execution reuses the exact PIN-path pipeline (T1 registration, T2 enforcement point, T3
  finalization); only the *source of authorization* differs. Any check that does not pass
  leaves the draft confirmable by PIN: this path can fail safe but never fail open.
- Callers allowed by the architecture test: ``conversation.service`` and ``api.v1.autopay``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import clock
from app.core.config import Settings
from app.core.errors import ShieldError
from app.modules.agentshield.mandate import format_utc_datetime, parse_idempotency_key_digest
from app.modules.agentshield.standing_mandate import (
    STANDING_MANDATE_SCHEMA_VERSION,
    autopay_execution_key_digest,
    compute_standing_mandate_fingerprint,
    compute_standing_mandate_mac,
)
from app.modules.audit.models import SecurityEvent
from app.modules.identity.models import DemoSession
from app.modules.identity.security import AuthenticatedSession
from app.modules.registry.models import Merchant
from app.modules.shared.constants import (
    AUTOPAY_MAX_AMOUNT_VND,
    AUTOPAY_REGISTERED_TTL_SECONDS,
    POLICY_VERSION,
)
from app.modules.transaction.confirm_service import (
    _execute_t2_transfer,
    _finalize_t3_failure,
    _PolicyRejected,
    _register_t1,
    _SessionAuthLost,
    _verify_pin_with_quota,
)
from app.modules.transaction.models import DraftVersion, StandingMandate, TransactionDraft


def _effective_status(row: StandingMandate, now: datetime) -> str:
    if row.status == "ACTIVE" and row.expires_at <= now:
        return "EXPIRED"
    return row.status


def standing_mandate_view(
    row: StandingMandate, merchant_name: str, now: datetime
) -> dict[str, Any]:
    return {
        "standingMandateId": str(row.id),
        "merchantId": str(row.merchant_id),
        "merchantName": merchant_name,
        "billType": row.bill_type,
        "maxAmountVnd": int(row.max_amount_vnd),
        "status": _effective_status(row, now),
        "createdAt": format_utc_datetime(row.created_at),
        "expiresAt": format_utc_datetime(row.expires_at),
        "revokedAt": format_utc_datetime(row.revoked_at) if row.revoked_at else None,
    }


async def _merchant_names(db: AsyncSession, session_id: UUID) -> dict[UUID, str]:
    rows = (
        await db.execute(
            select(Merchant.id, Merchant.display_name).where(Merchant.session_id == session_id)
        )
    ).all()
    return {mid: name for mid, name in rows}


async def list_standing_mandates(
    db: AsyncSession, *, session_id: UUID
) -> list[dict[str, Any]]:
    now = await clock.db_clock(db)
    rows = (
        await db.execute(
            select(StandingMandate)
            .where(StandingMandate.session_id == session_id)
            .order_by(StandingMandate.created_at.desc(), StandingMandate.id.desc())
            .limit(20)
        )
    ).scalars().all()
    names = await _merchant_names(db, session_id)
    return [standing_mandate_view(r, names.get(r.merchant_id, "Đối tác"), now) for r in rows]


def _security_event(
    *,
    session_id: UUID,
    action: str,
    reason_code: str,
    now: datetime,
    metadata: dict[str, Any],
) -> SecurityEvent:
    return SecurityEvent(
        id=uuid4(),
        session_id=session_id,
        correlation_id=uuid4(),
        source="AGENT_SHIELD",
        action=action,
        decision="ALLOW",
        reason_code=reason_code,
        policy_version=POLICY_VERSION,
        snapshot_hash=None,
        transaction_id=None,
        safe_metadata=metadata,
        created_at=now,
    )


async def create_standing_mandate(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    settings: Settings,
    current_session: AuthenticatedSession,
    raw_idempotency_key: str | None,
    merchant_id: UUID,
    bill_type: str,
    max_amount_vnd: int,
    demo_pin: str,
) -> tuple[int, dict[str, Any]]:
    if bill_type != "ELECTRICITY" or not (1 <= max_amount_vnd <= AUTOPAY_MAX_AMOUNT_VND):
        raise ShieldError(
            status_code=422,
            code="BUSINESS_VALIDATION_FAILED",
            message="Hạn mức ủy quyền phải từ 1 đến 2.000.000 đ cho hóa đơn điện.",
        )
    key_digest = parse_idempotency_key_digest(raw_idempotency_key)
    fingerprint = compute_standing_mandate_fingerprint(
        merchant_id=merchant_id, bill_type=bill_type, max_amount_vnd=max_amount_vnd
    )
    session_id = current_session.session_id
    subject_id, pin_hash = await _verify_pin_with_quota(
        session_factory, session_id=session_id, draft_id=None, demo_pin=demo_pin
    )

    async with session_factory() as db:
        async with db.begin():
            sess = (
                await db.execute(
                    select(DemoSession).where(DemoSession.id == session_id).with_for_update()
                )
            ).scalar_one_or_none()
            now = await clock.db_clock(db)
            if (
                sess is None
                or sess.status != "ACTIVE"
                or sess.expires_at <= now
                or sess.subject_id != subject_id
                or sess.demo_pin_hash != pin_hash
            ):
                raise ShieldError(
                    status_code=401,
                    code="AUTH_REQUIRED",
                    message="Phiên không hợp lệ hoặc đã hết hạn.",
                )

            existing = (
                await db.execute(
                    select(StandingMandate).where(
                        StandingMandate.session_id == session_id,
                        StandingMandate.key_digest == key_digest,
                    )
                )
            ).scalar_one_or_none()
            names = await _merchant_names(db, session_id)
            if existing is not None:
                if existing.fingerprint != fingerprint:
                    raise ShieldError(
                        status_code=409,
                        code="IDEMPOTENCY_CONFLICT",
                        message="Idempotency-Key đã được dùng với điều khoản ủy quyền khác.",
                    )
                return 200, standing_mandate_view(
                    existing, names.get(existing.merchant_id, "Đối tác"), now
                )

            merchant = (
                await db.execute(
                    select(Merchant)
                    .where(Merchant.session_id == session_id, Merchant.id == merchant_id)
                    .with_for_update(read=True)
                )
            ).scalar_one_or_none()
            if merchant is None:
                raise ShieldError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="Không tìm thấy nhà cung cấp trong phiên hiện tại.",
                )
            if (
                merchant.category != "UTILITY"
                or merchant.status != "ACTIVE"
                or merchant.verified is not True
            ):
                raise ShieldError(
                    status_code=403,
                    code="MERCHANT_UNVERIFIED",
                    message="Chỉ ủy quyền tự trả cho nhà cung cấp điện đã xác minh.",
                )

            # Replacing terms is an explicit, PIN-confirmed user action: revoke the old one.
            previous = (
                await db.execute(
                    select(StandingMandate)
                    .where(
                        StandingMandate.session_id == session_id,
                        StandingMandate.merchant_id == merchant_id,
                        StandingMandate.bill_type == bill_type,
                        StandingMandate.status == "ACTIVE",
                    )
                    .with_for_update()
                )
            ).scalars().all()
            for prev in previous:
                prev.status = "REVOKED"
                prev.revoked_at = now
                prev.revoke_reason = "USER_REVOKED"
            if previous:
                await db.flush()

            ttl = timedelta(seconds=AUTOPAY_REGISTERED_TTL_SECONDS)
            expires_at = min(now + ttl, sess.expires_at)
            sm_id = uuid4()
            nonce = uuid4()
            mac = compute_standing_mandate_mac(
                signing_key=settings.mandate_hmac_key,
                key_id=settings.mandate_key_id,
                standing_mandate_id=sm_id,
                session_id=session_id,
                subject_id=sess.subject_id,
                merchant_id=merchant_id,
                bill_type=bill_type,
                max_amount_vnd=max_amount_vnd,
                nonce=nonce,
                created_at=now,
                expires_at=expires_at,
            )
            row = StandingMandate(
                session_id=session_id,
                id=sm_id,
                subject_id=sess.subject_id,
                operation="PAY_BILL",
                merchant_id=merchant_id,
                bill_type=bill_type,
                max_amount_vnd=max_amount_vnd,
                max_executions_per_bill=1,
                status="ACTIVE",
                key_digest=key_digest,
                fingerprint=fingerprint,
                key_id=settings.mandate_key_id,
                nonce=nonce,
                mac=mac,
                payload_schema_version=STANDING_MANDATE_SCHEMA_VERSION,
                created_at=now,
                expires_at=expires_at,
                revoked_at=None,
                revoke_reason=None,
            )
            db.add(row)
            db.add(
                _security_event(
                    session_id=session_id,
                    action="STANDING_MANDATE_ISSUED",
                    reason_code="ALLOWED",
                    now=now,
                    metadata={
                        "standingMandateId": str(sm_id),
                        "operation": "PAY_BILL",
                        "billType": bill_type,
                        "maxAmountVnd": max_amount_vnd,
                        "replacedCount": len(previous),
                    },
                )
            )
            return 201, standing_mandate_view(row, merchant.display_name, now)


async def revoke_standing_mandate(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    current_session: AuthenticatedSession,
    standing_mandate_id: UUID,
) -> dict[str, Any]:
    session_id = current_session.session_id
    async with session_factory() as db:
        async with db.begin():
            row = (
                await db.execute(
                    select(StandingMandate)
                    .where(
                        StandingMandate.session_id == session_id,
                        StandingMandate.id == standing_mandate_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if row is None:
                raise ShieldError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="Không tìm thấy ủy quyền trong phiên hiện tại.",
                )
            now = await clock.db_clock(db)
            if row.status == "ACTIVE":
                row.status = "REVOKED"
                row.revoked_at = now
                row.revoke_reason = "USER_REVOKED"
                db.add(
                    _security_event(
                        session_id=session_id,
                        action="STANDING_MANDATE_REVOKED",
                        reason_code="USER_REVOKED",
                        now=now,
                        metadata={"standingMandateId": str(row.id)},
                    )
                )
            names = await _merchant_names(db, session_id)
            return standing_mandate_view(row, names.get(row.merchant_id, "Đối tác"), now)


async def revoke_all_active_for_session(
    db: AsyncSession, *, session_id: UUID, now: datetime, reason: str
) -> int:
    """Revoke every ACTIVE standing mandate of a session inside the caller's transaction."""
    result = await db.execute(
        update(StandingMandate)
        .where(StandingMandate.session_id == session_id, StandingMandate.status == "ACTIVE")
        .values(status="REVOKED", revoked_at=now, revoke_reason=reason)
        .returning(StandingMandate.id)
    )
    revoked = list(result.scalars().all())
    if revoked:
        db.add(
            _security_event(
                session_id=session_id,
                action="STANDING_MANDATE_REVOKED",
                reason_code=reason,
                now=now,
                metadata={"revokedCount": len(revoked)},
            )
        )
    return len(revoked)


@dataclass(frozen=True, slots=True)
class AutopayOutcome:
    status: str  # EXECUTED | NOT_COVERED | NO_MANDATE
    reason_code: str | None = None
    transaction_id: UUID | None = None
    total_vnd: int | None = None
    mandate: dict[str, Any] | None = None


async def try_execute_within_standing_mandate(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    settings: Settings,
    session_id: UUID,
    draft_id: UUID,
    draft_version: int,
    dry_run: bool = False,
) -> AutopayOutcome:
    """Execute a freshly proposed PAY_BILL draft under an ACTIVE standing mandate, or decline.

    Only backend data decides coverage (bill amount from the draft snapshot built from
    ``bills.amount_vnd``, registry merchant). LLM slots are never an input here.
    """
    if not settings.public_confirm_enabled:
        return AutopayOutcome(status="NO_MANDATE")

    async with session_factory() as db:
        now = await clock.db_clock(db)
        sess = (
            await db.execute(select(DemoSession).where(DemoSession.id == session_id))
        ).scalar_one_or_none()
        ver = (
            await db.execute(
                select(DraftVersion)
                .join(
                    TransactionDraft,
                    (TransactionDraft.session_id == DraftVersion.session_id)
                    & (TransactionDraft.id == DraftVersion.draft_id),
                )
                .where(
                    DraftVersion.session_id == session_id,
                    DraftVersion.draft_id == draft_id,
                    DraftVersion.version == draft_version,
                    TransactionDraft.status == "AWAITING_CONFIRMATION",
                )
            )
        ).scalar_one_or_none()
        if (
            sess is None
            or sess.status != "ACTIVE"
            or ver is None
            or ver.operation != "PAY_BILL"
            or ver.merchant_id is None
        ):
            await db.rollback()
            return AutopayOutcome(status="NO_MANDATE")
        standing = (
            await db.execute(
                select(StandingMandate)
                .where(
                    StandingMandate.session_id == session_id,
                    StandingMandate.merchant_id == ver.merchant_id,
                    StandingMandate.bill_type == "ELECTRICITY",
                    StandingMandate.status == "ACTIVE",
                )
                .order_by(StandingMandate.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if standing is None:
            await db.rollback()
            return AutopayOutcome(status="NO_MANDATE")
        names = await _merchant_names(db, session_id)
        view = standing_mandate_view(standing, names.get(standing.merchant_id, "Đối tác"), now)
        subject_id = sess.subject_id
        pin_hash = sess.demo_pin_hash
        total_vnd = int(ver.total_vnd)
        sm_id = standing.id
        sm_expires_at = standing.expires_at
        sm_max_amount = int(standing.max_amount_vnd)
        await db.rollback()

    if sm_expires_at <= now:
        return AutopayOutcome(
            status="NOT_COVERED", reason_code="STANDING_MANDATE_EXPIRED", mandate=view
        )
    if total_vnd > sm_max_amount:
        return AutopayOutcome(
            status="NOT_COVERED",
            reason_code="STANDING_MANDATE_LIMIT_EXCEEDED",
            total_vnd=total_vnd,
            mandate=view,
        )
    if dry_run:
        # A covering mandate exists, but this turn carried risk/untrusted signals: require PIN.
        return AutopayOutcome(
            status="NOT_COVERED",
            reason_code="RISK_SIGNAL_REQUIRES_PIN",
            total_vnd=total_vnd,
            mandate=view,
        )

    key_digest = autopay_execution_key_digest(
        standing_mandate_id=sm_id, draft_id=draft_id, draft_version=draft_version
    )
    try:
        request_id, replay = await _register_t1(
            session_factory,
            settings=settings,
            session_id=session_id,
            expected_subject_id=subject_id,
            expected_pin_hash=pin_hash,
            draft_id=draft_id,
            expected_version=draft_version,
            key_digest=key_digest,
            authorization_kind="STANDING_MANDATE",
            standing_mandate_id=sm_id,
        )
    except ShieldError as exc:
        return AutopayOutcome(status="NOT_COVERED", reason_code=exc.code, mandate=view)
    except SQLAlchemyError:
        return AutopayOutcome(
            status="NOT_COVERED", reason_code="SECURITY_CHECK_UNAVAILABLE", mandate=view
        )

    if request_id is None:
        assert replay is not None
        if replay.get("status") == "SUCCEEDED" and replay.get("transactionId"):
            return AutopayOutcome(
                status="EXECUTED",
                transaction_id=UUID(str(replay["transactionId"])),
                total_vnd=total_vnd,
                mandate=view,
            )
        return AutopayOutcome(
            status="NOT_COVERED",
            reason_code=str(replay.get("reasonCode") or "POLICY_DENIED"),
            mandate=view,
        )

    failure_reason: str
    try:
        result = await _execute_t2_transfer(
            session_factory,
            settings=settings,
            session_id=session_id,
            expected_subject_id=subject_id,
            expected_pin_hash=pin_hash,
            draft_id=draft_id,
            request_id=request_id,
        )
        if result.get("status") == "SUCCEEDED" and result.get("transactionId"):
            return AutopayOutcome(
                status="EXECUTED",
                transaction_id=UUID(str(result["transactionId"])),
                total_vnd=total_vnd,
                mandate=view,
            )
        return AutopayOutcome(
            status="NOT_COVERED",
            reason_code=str(result.get("reasonCode") or "POLICY_DENIED"),
            mandate=view,
        )
    except _SessionAuthLost:
        failure_reason = "POLICY_DENIED"
    except _PolicyRejected as rejected:
        failure_reason = rejected.reason_code
    except SQLAlchemyError:
        failure_reason = "TRANSACTION_ROLLED_BACK"

    try:
        finalized = await _finalize_t3_failure(
            session_factory,
            session_id=session_id,
            draft_id=draft_id,
            request_id=request_id,
            reason_code=failure_reason,
        )
    except (SQLAlchemyError, ShieldError):
        # Outcome unknown: never claim success. The draft stays the user's to confirm by PIN;
        # T1 refuses a second confirmation while this request is PENDING or SUCCEEDED.
        return AutopayOutcome(
            status="NOT_COVERED",
            reason_code="CONFIRMATION_OUTCOME_UNAVAILABLE",
            mandate=view,
        )
    if finalized.get("status") == "SUCCEEDED" and finalized.get("transactionId"):
        return AutopayOutcome(
            status="EXECUTED",
            transaction_id=UUID(str(finalized["transactionId"])),
            total_vnd=total_vnd,
            mandate=view,
        )
    return AutopayOutcome(
        status="NOT_COVERED",
        reason_code=str(finalized.get("reasonCode") or failure_reason),
        mandate=view,
    )
