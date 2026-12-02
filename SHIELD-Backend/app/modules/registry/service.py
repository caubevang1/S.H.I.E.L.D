from __future__ import annotations

import secrets
import unicodedata
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.errors import SafeErrorDetail, TrustPayError
from app.modules.identity.models import User
from app.modules.registry.models import Contact
from app.modules.wallet.models import Wallet


@dataclass(frozen=True, slots=True)
class MaskedContactDto:
    contact_id: UUID
    display_name: str
    masked_account: str
    is_trustpay_user: bool = False


def normalize_vietnamese_name(raw: str) -> str:
    """Unicode NFC + casefold keeping Vietnamese diacritics (Doc 07 §5.2 & Doc 12 §12.4.3)."""
    return unicodedata.normalize("NFC", raw).strip().casefold()


def _escape_like_prefix(prefix: str) -> str:
    return prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    if not domain:
        return "••••"
    prefix = local[:2] if len(local) >= 2 else local[:1]
    return f"{prefix}***@{domain}"


async def list_contacts(
    db: AsyncSession,
    *,
    session_id: UUID,
    query: str | None = None,
) -> list[MaskedContactDto]:
    stmt = select(Contact).where(
        Contact.session_id == session_id,
        Contact.status == "ACTIVE",
    )
    if query is not None:
        normalized_q = normalize_vietnamese_name(query)
        prefix_pattern = _escape_like_prefix(normalized_q)
        stmt = stmt.where(Contact.normalized_name.like(prefix_pattern, escape="\\"))
    stmt = stmt.order_by(Contact.normalized_name.asc(), Contact.id.asc())
    rows = (await db.execute(stmt)).scalars().all()
    return [
        MaskedContactDto(
            contact_id=row.id,
            display_name=row.display_name,
            masked_account=row.masked_account,
            is_trustpay_user=row.linked_user_id is not None,
        )
        for row in rows
    ]


async def create_contact(
    db: AsyncSession,
    *,
    session_id: UUID,
    current_user_id: UUID | None,
    display_name: str,
    recipient_email: str | None = None,
    account_label: str | None = None,
) -> MaskedContactDto:
    clean_name = " ".join(display_name.strip().split())
    if not (1 <= len(clean_name) <= 60):
        raise TrustPayError(
            status_code=422,
            code="BUSINESS_VALIDATION_FAILED",
            message="Tên người nhận phải từ 1 đến 60 ký tự.",
            details=[SafeErrorDetail(field="displayName", issue="INVALID_LENGTH")],
        )

    linked_user_id: UUID | None = None
    masked_account: str

    if recipient_email is not None and recipient_email.strip():
        clean_email = recipient_email.strip().lower()
        target_user = (
            await db.execute(
                select(User.id, User.email).where(
                    User.email == clean_email, User.status == "ACTIVE"
                )
            )
        ).one_or_none()
        await db.rollback()
        if target_user is None:
            raise TrustPayError(
                status_code=404,
                code="RECIPIENT_USER_NOT_FOUND",
                message="Không tìm thấy tài khoản TrustPay nào sử dụng email này.",
                details=[SafeErrorDetail(field="recipientEmail", issue="NOT_FOUND")],
            )
        if current_user_id is not None and target_user.id == current_user_id:
            raise TrustPayError(
                status_code=422,
                code="BUSINESS_VALIDATION_FAILED",
                message="Không thể thêm chính tài khoản của bạn vào danh bạ.",
                details=[SafeErrorDetail(field="recipientEmail", issue="SELF_TRANSFER")],
            )
        linked_user_id = target_user.id
        masked_account = mask_email(target_user.email)
    else:
        raw_label = (account_label or "").strip()
        if raw_label:
            digits = "".join(ch for ch in raw_label if ch.isdigit())
            masked_account = f"•••• {digits[-4:]}" if len(digits) >= 4 else raw_label[:24]
        else:
            masked_account = f"•••• {secrets.randbelow(9000) + 1000}"

    contact_id = uuid4()
    payee_wallet_id = uuid4()

    async with db.begin():
        now = await clock.db_clock(db)
        db.add(
            Wallet(
                session_id=session_id,
                id=payee_wallet_id,
                kind="PAYEE",
                opening_balance_vnd=0,
                balance_vnd=0,
                version=1,
                status="ACTIVE",
                created_at=now,
            )
        )
        await db.flush()
        db.add(
            Contact(
                session_id=session_id,
                id=contact_id,
                display_name=clean_name,
                normalized_name=normalize_vietnamese_name(clean_name),
                masked_account=masked_account,
                target_wallet_id=payee_wallet_id,
                linked_user_id=linked_user_id,
                status="ACTIVE",
                version=1,
            )
        )

    return MaskedContactDto(
        contact_id=contact_id,
        display_name=clean_name,
        masked_account=masked_account,
        is_trustpay_user=linked_user_id is not None,
    )


async def delete_contact(
    db: AsyncSession,
    *,
    session_id: UUID,
    contact_id: UUID,
) -> None:
    async with db.begin():
        row = (
            await db.execute(
                select(Contact)
                .where(
                    Contact.session_id == session_id,
                    Contact.id == contact_id,
                    Contact.status == "ACTIVE",
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if row is None:
            raise TrustPayError(
                status_code=404,
                code="RESOURCE_NOT_FOUND",
                message="Không tìm thấy người nhận trong danh bạ.",
            )
        row.status = "INACTIVE"
        row.version = int(row.version) + 1
