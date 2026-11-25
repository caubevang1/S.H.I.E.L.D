from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.errors import TrustPayError
from app.modules.agentshield.guardian import sanitize_user_text
from app.modules.agentshield.mandate import format_utc_datetime, sha256_canonical
from app.modules.audit.models import SecurityEvent
from app.modules.identity.models import DemoSession
from app.modules.registry.models import Contact
from app.modules.shared.constants import (
    CURRENCY_VND,
    DRAFT_TTL_SECONDS,
    FEE_VND,
    MAX_TRANSFER_VND,
    POLICY_VERSION,
)
from app.modules.transaction.models import (
    ConfirmationRequest,
    DraftVersion,
    Mandate,
    Transaction,
    TransactionDraft,
)
from app.modules.wallet.models import Wallet

MAX_VERSION = 2_147_483_647


async def db_clock(db: AsyncSession) -> datetime:
    return await clock.db_clock(db)


def build_transfer_snapshot(
    *,
    session_id: UUID,
    draft_id: UUID,
    version: int,
    source_wallet_id: UUID,
    destination_wallet_id: UUID,
    contact_id: UUID,
    contact_version: int,
    contact_display_name: str,
    contact_masked_account: str,
    amount_vnd: int,
    note: str,
) -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "sessionId": str(session_id),
        "draftId": str(draft_id),
        "version": version,
        "operation": "TRANSFER",
        "contactVersion": contact_version,
        "destinationWalletId": str(destination_wallet_id),
        "display": {
            "source": {
                "walletId": str(source_wallet_id),
                "displayName": "Ví demo",
            },
            "recipient": {
                "type": "CONTACT",
                "id": str(contact_id),
                "displayName": contact_display_name,
                "maskedAccount": contact_masked_account,
            },
            "amountVnd": amount_vnd,
            "feeVnd": FEE_VND,
            "totalVnd": amount_vnd + FEE_VND,
            "currency": CURRENCY_VND,
            "note": note,
            "operationDetails": {},
        },
    }


def draft_dto_from_version(
    *,
    draft: TransactionDraft,
    version_row: DraftVersion,
    effective_status: str,
    confirmation_pending: bool,
    transaction_id: UUID | None,
) -> dict[str, Any]:
    display = version_row.snapshot_data["display"]
    return {
        "draftId": str(draft.id),
        "operation": draft.operation,
        "status": effective_status,
        "version": version_row.version,
        "confirmationPending": confirmation_pending,
        "transactionId": str(transaction_id) if transaction_id is not None else None,
        "correlationId": str(draft.correlation_id),
        "source": display["source"],
        "recipient": display["recipient"],
        "amountVnd": int(version_row.amount_vnd),
        "feeVnd": int(version_row.fee_vnd),
        "totalVnd": int(version_row.total_vnd),
        "currency": version_row.currency,
        "note": version_row.note,
        "operationDetails": display["operationDetails"],
        "createdAt": format_utc_datetime(draft.created_at),
        "expiresAt": format_utc_datetime(draft.expires_at),
    }


async def create_transfer_draft(
    db: AsyncSession,
    *,
    session_id: UUID,
    correlation_id: UUID,
    contact_id: UUID,
    amount_vnd: int,
    note: str = "",
) -> dict[str, Any]:
    if type(amount_vnd) is not int or amount_vnd < 1:
        raise TrustPayError(
            status_code=422,
            code="BUSINESS_VALIDATION_FAILED",
            message="Số tiền giao dịch phải là số nguyên dương VND.",
        )
    if amount_vnd > MAX_TRANSFER_VND:
        raise TrustPayError(
            status_code=422,
            code="OVER_LIMIT",
            message="Số tiền vượt quá hạn mức 5.000.000 đ mỗi lệnh.",
        )

    cleaned_note = sanitize_user_text(note)[:140]

    # Lock order (Doc 04 §4.1): demo_sessions -> contact (FOR SHARE) -> wallets
    sess = (
        await db.execute(
            select(DemoSession).where(DemoSession.id == session_id).with_for_update()
        )
    ).scalar_one_or_none()
    now = await clock.db_clock(db)
    if sess is None or sess.status != "ACTIVE" or sess.expires_at <= now:
        raise TrustPayError(
            status_code=401,
            code="AUTH_REQUIRED",
            message="Phiên demo không hợp lệ hoặc đã hết hạn.",
        )

    contact = (
        await db.execute(
            select(Contact)
            .where(
                Contact.session_id == session_id,
                Contact.id == contact_id,
            )
            .with_for_update(read=True)
        )
    ).scalar_one_or_none()
    if contact is None:
        raise TrustPayError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="Không tìm thấy người nhận hợp lệ trong phiên.",
        )
    if contact.status != "ACTIVE":
        raise TrustPayError(
            status_code=403,
            code="PAYEE_NOT_ALLOWED",
            message="Người nhận không còn hoạt động trong phiên hiện tại.",
        )

    source_wallet = (
        await db.execute(
            select(Wallet).where(
                Wallet.session_id == session_id,
                Wallet.kind == "USER",
                Wallet.status == "ACTIVE",
            )
        )
    ).scalar_one_or_none()
    dest_wallet = (
        await db.execute(
            select(Wallet).where(
                Wallet.session_id == session_id,
                Wallet.id == contact.target_wallet_id,
                Wallet.kind == "PAYEE",
                Wallet.status == "ACTIVE",
            )
        )
    ).scalar_one_or_none()
    if source_wallet is None or dest_wallet is None or source_wallet.id == dest_wallet.id:
        raise TrustPayError(
            status_code=403,
            code="PAYEE_NOT_ALLOWED",
            message="Ví người nhận không hợp lệ trong phiên hiện tại.",
        )

    draft_id = uuid4()
    expires_at = now + timedelta(seconds=DRAFT_TTL_SECONDS)
    snapshot = build_transfer_snapshot(
        session_id=session_id,
        draft_id=draft_id,
        version=1,
        source_wallet_id=source_wallet.id,
        destination_wallet_id=dest_wallet.id,
        contact_id=contact.id,
        contact_version=contact.version,
        contact_display_name=contact.display_name,
        contact_masked_account=contact.masked_account,
        amount_vnd=amount_vnd,
        note=cleaned_note,
    )
    snap_hash = sha256_canonical(snapshot)

    draft_row = TransactionDraft(
        session_id=session_id,
        id=draft_id,
        operation="TRANSFER",
        current_version=1,
        status="AWAITING_CONFIRMATION",
        correlation_id=correlation_id,
        created_at=now,
        expires_at=expires_at,
    )
    version_row = DraftVersion(
        session_id=session_id,
        draft_id=draft_id,
        version=1,
        operation="TRANSFER",
        source_wallet_id=source_wallet.id,
        destination_wallet_id=dest_wallet.id,
        contact_id=contact.id,
        contact_version=contact.version,
        bill_id=None,
        cart_id=None,
        merchant_id=None,
        amount_vnd=amount_vnd,
        fee_vnd=FEE_VND,
        total_vnd=amount_vnd + FEE_VND,
        currency=CURRENCY_VND,
        note=cleaned_note,
        snapshot_schema_version=1,
        snapshot_data=snapshot,
        snapshot_hash=snap_hash,
        created_at=now,
    )
    db.add(draft_row)
    await db.flush()
    db.add(version_row)
    db.add(
        SecurityEvent(
            id=uuid4(),
            session_id=session_id,
            correlation_id=correlation_id,
            source="TOOL_GATEWAY",
            action="DRAFT_PREPARED",
            decision="ALLOW",
            reason_code="DRAFT_PREPARED",
            policy_version=POLICY_VERSION,
            snapshot_hash=snap_hash,
            transaction_id=None,
            safe_metadata={"operation": "TRANSFER", "draftVersion": 1},
            created_at=now,
        )
    )
    await db.flush()
    return draft_dto_from_version(
        draft=draft_row,
        version_row=version_row,
        effective_status="AWAITING_CONFIRMATION",
        confirmation_pending=False,
        transaction_id=None,
    )


async def get_draft_view(
    db: AsyncSession,
    *,
    session_id: UUID,
    draft_id: UUID,
) -> dict[str, Any]:
    draft = (
        await db.execute(
            select(TransactionDraft).where(
                TransactionDraft.session_id == session_id,
                TransactionDraft.id == draft_id,
            )
        )
    ).scalar_one_or_none()
    if draft is None:
        raise TrustPayError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="Không tìm thấy bản nháp giao dịch trong phiên hiện tại.",
        )

    version_row = (
        await db.execute(
            select(DraftVersion).where(
                DraftVersion.session_id == session_id,
                DraftVersion.draft_id == draft.id,
                DraftVersion.version == draft.current_version,
            )
        )
    ).scalar_one()

    pending_id = (
        await db.execute(
            select(ConfirmationRequest.id).where(
                ConfirmationRequest.session_id == session_id,
                ConfirmationRequest.draft_id == draft.id,
                ConfirmationRequest.status == "PENDING",
            )
        )
    ).scalar_one_or_none()
    confirmation_pending = pending_id is not None

    tx_id: UUID | None = None
    if draft.status == "SUCCEEDED":
        tx_id = (
            await db.execute(
                select(Transaction.id).where(
                    Transaction.session_id == session_id,
                    Transaction.draft_id == draft.id,
                )
            )
        ).scalar_one_or_none()

    now = await clock.db_clock(db)
    effective_status = draft.status
    if (
        draft.status == "AWAITING_CONFIRMATION"
        and draft.expires_at <= now
        and not confirmation_pending
    ):
        effective_status = "EXPIRED"

    dto = draft_dto_from_version(
        draft=draft,
        version_row=version_row,
        effective_status=effective_status,
        confirmation_pending=confirmation_pending,
        transaction_id=tx_id,
    )
    await db.rollback()
    return dto


async def patch_transfer_draft(
    db: AsyncSession,
    *,
    session_id: UUID,
    draft_id: UUID,
    expected_version: int,
    amount_vnd: int | None = None,
    contact_id: UUID | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    if amount_vnd is None and contact_id is None and note is None:
        raise TrustPayError(
            status_code=422,
            code="BUSINESS_VALIDATION_FAILED",
            message="Cần cung cấp ít nhất một trường để cập nhật bản nháp.",
        )
    if amount_vnd is not None:
        if type(amount_vnd) is not int or amount_vnd < 1:
            raise TrustPayError(
                status_code=422,
                code="BUSINESS_VALIDATION_FAILED",
                message="Số tiền phải là số nguyên dương.",
            )
        if amount_vnd > MAX_TRANSFER_VND:
            raise TrustPayError(
                status_code=422,
                code="OVER_LIMIT",
                message="Số tiền vượt quá hạn mức 5.000.000 đ mỗi lệnh.",
            )

    async with db.begin():
        # §4.1 lock order: session -> draft -> confirmation -> mandate -> contact (FOR SHARE)
        sess = (
            await db.execute(
                select(DemoSession).where(DemoSession.id == session_id).with_for_update()
            )
        ).scalar_one_or_none()
        now = await clock.db_clock(db)
        if sess is None or sess.status != "ACTIVE" or sess.expires_at <= now:
            raise TrustPayError(
                status_code=401,
                code="AUTH_REQUIRED",
                message="Phiên demo không hợp lệ hoặc đã hết hạn.",
            )

        draft = (
            await db.execute(
                select(TransactionDraft)
                .where(
                    TransactionDraft.session_id == session_id,
                    TransactionDraft.id == draft_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if draft is None:
            raise TrustPayError(
                status_code=404,
                code="RESOURCE_NOT_FOUND",
                message="Không tìm thấy bản nháp giao dịch.",
            )
        if draft.operation != "TRANSFER":
            raise TrustPayError(
                status_code=422,
                code="BUSINESS_VALIDATION_FAILED",
                message="Bản nháp này không hỗ trợ trường chỉnh sửa chuyển tiền.",
            )
        if draft.status == "SUCCEEDED":
            raise TrustPayError(
                status_code=409,
                code="DRAFT_ALREADY_SUCCEEDED",
                message="Giao dịch đã hoàn tất, không thể chỉnh sửa.",
            )
        if draft.status == "CANCELLED":
            raise TrustPayError(
                status_code=409,
                code="DRAFT_CANCELLED",
                message="Bản nháp đã bị hủy, không thể chỉnh sửa.",
            )
        if expected_version != draft.current_version:
            raise TrustPayError(
                status_code=409,
                code="SNAPSHOT_CHANGED",
                message="Phiên bản bản nháp đã thay đổi, vui lòng tải lại thẻ.",
            )

        current_ver_row = (
            await db.execute(
                select(DraftVersion).where(
                    DraftVersion.session_id == session_id,
                    DraftVersion.draft_id == draft.id,
                    DraftVersion.version == draft.current_version,
                )
            )
        ).scalar_one()

        pending_req = (
            await db.execute(
                select(ConfirmationRequest)
                .where(
                    ConfirmationRequest.session_id == session_id,
                    ConfirmationRequest.draft_id == draft.id,
                    ConfirmationRequest.status == "PENDING",
                )
                .with_for_update()
            )
        ).scalar_one_or_none()

        pending_mandate: Mandate | None = None
        if pending_req is not None:
            pending_mandate = (
                await db.execute(
                    select(Mandate)
                    .where(
                        Mandate.session_id == session_id,
                        Mandate.request_id == pending_req.id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if (
                pending_mandate is None
                or pending_mandate.status != "ISSUED"
                or pending_req.draft_version != draft.current_version
            ):
                raise TrustPayError(
                    status_code=503,
                    code="API_UNAVAILABLE",
                    message="Không thể xác minh trạng thái ủy quyền hiện tại.",
                )

        target_contact_id = contact_id or current_ver_row.contact_id
        assert target_contact_id is not None
        contact = (
            await db.execute(
                select(Contact)
                .where(
                    Contact.session_id == session_id,
                    Contact.id == target_contact_id,
                )
                .with_for_update(read=True)
            )
        ).scalar_one_or_none()
        if contact is None:
            raise TrustPayError(
                status_code=404,
                code="RESOURCE_NOT_FOUND",
                message="Không tìm thấy người nhận trong phiên hiện tại.",
            )
        if contact.status != "ACTIVE":
            raise TrustPayError(
                status_code=403,
                code="PAYEE_NOT_ALLOWED",
                message="Người nhận không còn hoạt động trong phiên hiện tại.",
            )

        dest_wallet = (
            await db.execute(
                select(Wallet).where(
                    Wallet.session_id == session_id,
                    Wallet.id == contact.target_wallet_id,
                    Wallet.kind == "PAYEE",
                    Wallet.status == "ACTIVE",
                )
            )
        ).scalar_one_or_none()
        if dest_wallet is None or dest_wallet.id == current_ver_row.source_wallet_id:
            raise TrustPayError(
                status_code=403,
                code="PAYEE_NOT_ALLOWED",
                message="Ví người nhận không hợp lệ trong phiên hiện tại.",
            )

        now = await clock.db_clock(db)
        if draft.status == "EXPIRED" or draft.expires_at <= now:
            raise TrustPayError(
                status_code=409,
                code="DRAFT_EXPIRED",
                message="Bản nháp đã hết hạn.",
            )

        new_amount = current_ver_row.amount_vnd if amount_vnd is None else amount_vnd
        new_note = (
            current_ver_row.note
            if note is None
            else sanitize_user_text(note)[:140]
        )
        candidate_same_ver = build_transfer_snapshot(
            session_id=session_id,
            draft_id=draft.id,
            version=draft.current_version,
            source_wallet_id=current_ver_row.source_wallet_id,
            destination_wallet_id=dest_wallet.id,
            contact_id=contact.id,
            contact_version=contact.version,
            contact_display_name=contact.display_name,
            contact_masked_account=contact.masked_account,
            amount_vnd=new_amount,
            note=new_note,
        )
        if candidate_same_ver == current_ver_row.snapshot_data:
            return draft_dto_from_version(
                draft=draft,
                version_row=current_ver_row,
                effective_status=draft.status,
                confirmation_pending=pending_req is not None,
                transaction_id=None,
            )

        if draft.current_version >= MAX_VERSION:
            raise TrustPayError(
                status_code=422,
                code="BUSINESS_VALIDATION_FAILED",
                message="Bản nháp đã đạt số phiên bản tối đa.",
            )

        next_version = draft.current_version + 1
        next_snapshot = build_transfer_snapshot(
            session_id=session_id,
            draft_id=draft.id,
            version=next_version,
            source_wallet_id=current_ver_row.source_wallet_id,
            destination_wallet_id=dest_wallet.id,
            contact_id=contact.id,
            contact_version=contact.version,
            contact_display_name=contact.display_name,
            contact_masked_account=contact.masked_account,
            amount_vnd=new_amount,
            note=new_note,
        )
        next_hash = sha256_canonical(next_snapshot)
        new_version_row = DraftVersion(
            session_id=session_id,
            draft_id=draft.id,
            version=next_version,
            operation="TRANSFER",
            source_wallet_id=current_ver_row.source_wallet_id,
            destination_wallet_id=dest_wallet.id,
            contact_id=contact.id,
            contact_version=contact.version,
            bill_id=None,
            cart_id=None,
            merchant_id=None,
            amount_vnd=new_amount,
            fee_vnd=FEE_VND,
            total_vnd=new_amount + FEE_VND,
            currency=CURRENCY_VND,
            note=new_note,
            snapshot_schema_version=1,
            snapshot_data=next_snapshot,
            snapshot_hash=next_hash,
            created_at=now,
        )
        db.add(new_version_row)
        draft.current_version = next_version

        if pending_req is not None and pending_mandate is not None:
            pending_mandate.status = "REVOKED"
            pending_req.status = "REJECTED"
            pending_req.reason_code = "SNAPSHOT_CHANGED"
            pending_req.finalized_at = now
            db.add(
                SecurityEvent(
                    id=uuid4(),
                    session_id=session_id,
                    correlation_id=draft.correlation_id,
                    source="AGENT_SHIELD",
                    action="CONFIRMATION_FINALIZED",
                    decision="BLOCK",
                    reason_code="SNAPSHOT_CHANGED",
                    policy_version=POLICY_VERSION,
                    snapshot_hash=next_hash,
                    transaction_id=None,
                    safe_metadata={"draftVersion": next_version},
                    created_at=now,
                )
            )

        db.add(
            SecurityEvent(
                id=uuid4(),
                session_id=session_id,
                correlation_id=draft.correlation_id,
                source="API",
                action="DRAFT_PREPARED",
                decision="ALLOW",
                reason_code="DRAFT_UPDATED",
                policy_version=POLICY_VERSION,
                snapshot_hash=next_hash,
                transaction_id=None,
                safe_metadata={"draftVersion": next_version},
                created_at=now,
            )
        )
        await db.flush()

        return draft_dto_from_version(
            draft=draft,
            version_row=new_version_row,
            effective_status=draft.status,
            confirmation_pending=False,
            transaction_id=None,
        )


async def cancel_draft(
    db: AsyncSession,
    *,
    session_id: UUID,
    draft_id: UUID,
    expected_version: int,
) -> dict[str, Any]:
    async with db.begin():
        sess = (
            await db.execute(
                select(DemoSession).where(DemoSession.id == session_id).with_for_update()
            )
        ).scalar_one_or_none()
        now = await clock.db_clock(db)
        if sess is None or sess.status != "ACTIVE" or sess.expires_at <= now:
            raise TrustPayError(
                status_code=401,
                code="AUTH_REQUIRED",
                message="Phiên demo không hợp lệ hoặc đã hết hạn.",
            )

        draft = (
            await db.execute(
                select(TransactionDraft)
                .where(
                    TransactionDraft.session_id == session_id,
                    TransactionDraft.id == draft_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if draft is None:
            raise TrustPayError(
                status_code=404,
                code="RESOURCE_NOT_FOUND",
                message="Không tìm thấy bản nháp giao dịch.",
            )
        if draft.status == "SUCCEEDED":
            raise TrustPayError(
                status_code=409,
                code="DRAFT_ALREADY_SUCCEEDED",
                message="Giao dịch đã hoàn tất, không thể hủy.",
            )
        if expected_version != draft.current_version:
            raise TrustPayError(
                status_code=409,
                code="SNAPSHOT_CHANGED",
                message="Phiên bản bản nháp đã thay đổi, không thể hủy.",
            )

        pending_req = (
            await db.execute(
                select(ConfirmationRequest)
                .where(
                    ConfirmationRequest.session_id == session_id,
                    ConfirmationRequest.draft_id == draft.id,
                    ConfirmationRequest.status == "PENDING",
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        pending_mandate: Mandate | None = None
        if pending_req is not None:
            pending_mandate = (
                await db.execute(
                    select(Mandate)
                    .where(
                        Mandate.session_id == session_id,
                        Mandate.request_id == pending_req.id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()

        now = await clock.db_clock(db)
        if draft.status == "CANCELLED":
            return {
                "draftId": str(draft.id),
                "version": draft.current_version,
                "status": "CANCELLED",
            }

        if (draft.status == "EXPIRED" or draft.expires_at <= now) and pending_req is None:
            raise TrustPayError(
                status_code=409,
                code="DRAFT_EXPIRED",
                message="Bản nháp đã hết hạn.",
            )

        draft.status = "CANCELLED"
        if pending_req is not None:
            if pending_mandate is not None and pending_mandate.status == "ISSUED":
                pending_mandate.status = "REVOKED"
            pending_req.status = "CANCELLED"
            pending_req.reason_code = "CONFIRMATION_CANCELLED"
            pending_req.finalized_at = now
            db.add(
                SecurityEvent(
                    id=uuid4(),
                    session_id=session_id,
                    correlation_id=draft.correlation_id,
                    source="AGENT_SHIELD",
                    action="CONFIRMATION_FINALIZED",
                    decision="BLOCK",
                    reason_code="CONFIRMATION_CANCELLED",
                    policy_version=POLICY_VERSION,
                    snapshot_hash=None,
                    transaction_id=None,
                    safe_metadata={"draftVersion": draft.current_version},
                    created_at=now,
                )
            )
        return {
            "draftId": str(draft.id),
            "version": draft.current_version,
            "status": "CANCELLED",
        }
