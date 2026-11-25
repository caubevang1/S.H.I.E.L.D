from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.errors import TrustPayError
from app.modules.agentshield.guardian import sanitize_user_text
from app.modules.agentshield.mandate import format_utc_datetime, sha256_canonical
from app.modules.agentshield.risk import detect_draft_risk_signals
from app.modules.audit.models import SecurityEvent
from app.modules.conversation.models import Conversation, Message
from app.modules.identity.models import DemoSession
from app.modules.registry.models import Bill, Cart, CartItem, CatalogItem, Contact, Merchant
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


def build_bill_snapshot(
    *,
    session_id: UUID,
    draft_id: UUID,
    version: int,
    source_wallet_id: UUID,
    destination_wallet_id: UUID,
    bill_id: UUID,
    bill_version: int,
    period_key: str,
    merchant_id: UUID,
    merchant_version: int,
    merchant_display_name: str,
    amount_vnd: int,
    note: str,
) -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "sessionId": str(session_id),
        "draftId": str(draft_id),
        "version": version,
        "operation": "PAY_BILL",
        "billId": str(bill_id),
        "billVersion": bill_version,
        "merchantId": str(merchant_id),
        "merchantVersion": merchant_version,
        "destinationWalletId": str(destination_wallet_id),
        "display": {
            "source": {
                "walletId": str(source_wallet_id),
                "displayName": "Ví demo",
            },
            "recipient": {
                "type": "MERCHANT",
                "id": str(merchant_id),
                "displayName": merchant_display_name,
                "maskedAccount": None,
            },
            "amountVnd": amount_vnd,
            "feeVnd": FEE_VND,
            "totalVnd": amount_vnd + FEE_VND,
            "currency": CURRENCY_VND,
            "note": note,
            "operationDetails": {
                "billId": str(bill_id),
                "billVersion": bill_version,
                "periodKey": period_key,
            },
        },
    }


def build_cinema_snapshot(
    *,
    session_id: UUID,
    draft_id: UUID,
    version: int,
    source_wallet_id: UUID,
    destination_wallet_id: UUID,
    cart_id: UUID,
    cart_version: int,
    merchant_id: UUID,
    merchant_version: int,
    merchant_display_name: str,
    items: Sequence[dict[str, Any]],
    catalog_versions: dict[str, int],
    total_vnd: int,
    note: str,
) -> dict[str, Any]:
    sorted_items = sorted(
        (
            {
                "itemId": str(item["itemId"]),
                "displayName": str(item["displayName"]),
                "quantity": int(item["quantity"]),
                "unitPriceVnd": int(item["unitPriceVnd"]),
                "lineTotalVnd": int(item["lineTotalVnd"]),
            }
            for item in items
        ),
        key=lambda row: str(row["itemId"]),
    )
    sorted_catalog_versions = {k: int(catalog_versions[k]) for k in sorted(catalog_versions)}
    return {
        "schemaVersion": 1,
        "sessionId": str(session_id),
        "draftId": str(draft_id),
        "version": version,
        "operation": "CINEMA_CHECKOUT",
        "cartId": str(cart_id),
        "cartVersion": cart_version,
        "merchantId": str(merchant_id),
        "merchantVersion": merchant_version,
        "destinationWalletId": str(destination_wallet_id),
        "catalogVersions": sorted_catalog_versions,
        "display": {
            "source": {
                "walletId": str(source_wallet_id),
                "displayName": "Ví demo",
            },
            "recipient": {
                "type": "MERCHANT",
                "id": str(merchant_id),
                "displayName": merchant_display_name,
                "maskedAccount": None,
            },
            "amountVnd": total_vnd,
            "feeVnd": FEE_VND,
            "totalVnd": total_vnd + FEE_VND,
            "currency": CURRENCY_VND,
            "note": note,
            "operationDetails": {
                "cartId": str(cart_id),
                "cartVersion": cart_version,
                "items": sorted_items,
            },
        },
    }


def compute_plan_impact(
    *,
    spending_plan: dict[str, Any] | None,
    balance_vnd: int,
    draft_total_vnd: int,
    effective_status: str,
) -> dict[str, Any] | None:
    if effective_status != "AWAITING_CONFIRMATION" or not isinstance(spending_plan, dict):
        return None
    raw_reserved = spending_plan.get("reservedVnd")
    if type(raw_reserved) is not int or raw_reserved <= 0:
        return None
    available_after = max(0, balance_vnd - raw_reserved)
    breach = max(0, draft_total_vnd - available_after)
    return {
        "reservedLabel": str(spending_plan.get("reservedLabel") or "Tiền nhà"),
        "reservedVnd": raw_reserved,
        "balanceVnd": balance_vnd,
        "availableAfterReserveVnd": available_after,
        "reserveBreachVnd": breach,
        "exceedsAvailableAfterReserve": breach > 0,
    }


async def _compute_draft_advisories(
    db: AsyncSession,
    *,
    session_id: UUID,
    draft: TransactionDraft,
    version_row: DraftVersion,
    effective_status: str,
) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    wallet_bal = (
        await db.execute(
            select(Wallet.balance_vnd).where(
                Wallet.session_id == session_id,
                Wallet.kind == "USER",
                Wallet.status == "ACTIVE",
            )
        )
    ).scalar_one_or_none()
    balance_vnd = int(wallet_bal) if wallet_bal is not None else 0

    conv_state: dict[str, Any] = {}
    conv_id = (
        await db.execute(
            select(Message.conversation_id)
            .where(
                Message.session_id == session_id,
                Message.draft_id == draft.id,
            )
            .order_by(Message.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if conv_id is not None:
        raw_state = (
            await db.execute(
                select(Conversation.state_data).where(
                    Conversation.session_id == session_id,
                    Conversation.id == conv_id,
                )
            )
        ).scalar_one_or_none()
        if isinstance(raw_state, dict):
            conv_state = raw_state
    else:
        raw_state = (
            await db.execute(
                select(Conversation.state_data)
                .where(
                    Conversation.session_id == session_id,
                    Conversation.status == "ACTIVE",
                )
                .order_by(Conversation.updated_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if isinstance(raw_state, dict):
            conv_state = raw_state

    raw_plan = conv_state.get("spendingPlan")
    spending_plan = raw_plan if isinstance(raw_plan, dict) else None
    plan_impact = compute_plan_impact(
        spending_plan=spending_plan,
        balance_vnd=balance_vnd,
        draft_total_vnd=int(version_row.total_vnd),
        effective_status=effective_status,
    )

    turn_signals: list[dict[str, str]] = []
    raw_by_draft = conv_state.get("turnRiskByDraft")
    if isinstance(raw_by_draft, dict):
        saved = raw_by_draft.get(str(draft.id))
        if isinstance(saved, list):
            turn_signals = [dict(s) for s in saved if isinstance(s, dict)]

    contact_names = (
        await db.execute(
            select(Contact.normalized_name).where(
                Contact.session_id == session_id,
                Contact.status == "ACTIVE",
            )
        )
    ).scalars().all()
    counts: dict[str, int] = {}
    for cname in contact_names:
        counts[cname] = counts.get(cname, 0) + 1
    dup_names = {k for k, cnt in counts.items() if cnt > 1}

    recipient_info = version_row.snapshot_data.get("display", {}).get("recipient", {})
    risk_signals = detect_draft_risk_signals(
        amount_vnd=int(version_row.total_vnd),
        balance_vnd=balance_vnd,
        recipient_type=str(recipient_info.get("type", "")),
        recipient_name=str(recipient_info.get("displayName", "")),
        duplicate_normalized_names=dup_names,
        existing_signals=turn_signals,
    )
    return plan_impact, risk_signals


def draft_dto_from_version(
    *,
    draft: TransactionDraft,
    version_row: DraftVersion,
    effective_status: str,
    confirmation_pending: bool,
    transaction_id: UUID | None,
    plan_impact: dict[str, Any] | None = None,
    risk_signals: list[dict[str, str]] | None = None,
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
        "planImpact": plan_impact,
        "riskSignals": list(risk_signals or []),
    }


async def _require_active_session_for_update(db: AsyncSession, session_id: UUID) -> datetime:
    sess = (
        await db.execute(select(DemoSession).where(DemoSession.id == session_id).with_for_update())
    ).scalar_one_or_none()
    now = await clock.db_clock(db)
    if sess is None or sess.status != "ACTIVE" or sess.expires_at <= now:
        raise TrustPayError(
            status_code=401,
            code="AUTH_REQUIRED",
            message="Phiên demo không hợp lệ hoặc đã hết hạn.",
        )
    return now


async def _get_active_user_wallet(db: AsyncSession, session_id: UUID) -> Wallet | None:
    return (
        await db.execute(
            select(Wallet).where(
                Wallet.session_id == session_id,
                Wallet.kind == "USER",
                Wallet.status == "ACTIVE",
            )
        )
    ).scalar_one_or_none()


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
    now = await _require_active_session_for_update(db, session_id)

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

    source_wallet = await _get_active_user_wallet(db, session_id)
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


async def create_bill_draft(
    db: AsyncSession,
    *,
    session_id: UUID,
    correlation_id: UUID,
    bill_id: UUID,
    note: str = "",
) -> dict[str, Any]:
    cleaned_note = sanitize_user_text(note)[:140]

    # Lock order (Doc 04 §4.1): demo_sessions -> bill (FOR SHARE) -> merchant (FOR SHARE) -> wallets
    now = await _require_active_session_for_update(db, session_id)

    bill = (
        await db.execute(
            select(Bill)
            .where(
                Bill.session_id == session_id,
                Bill.id == bill_id,
            )
            .with_for_update(read=True)
        )
    ).scalar_one_or_none()
    if bill is None:
        raise TrustPayError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="Không tìm thấy hóa đơn trong phiên hiện tại.",
        )

    merchant = (
        await db.execute(
            select(Merchant)
            .where(
                Merchant.session_id == session_id,
                Merchant.id == bill.merchant_id,
            )
            .with_for_update(read=True)
        )
    ).scalar_one_or_none()
    if merchant is None or merchant.status != "ACTIVE" or not merchant.verified:
        raise TrustPayError(
            status_code=403,
            code="MERCHANT_UNVERIFIED",
            message="Đơn vị cung cấp hóa đơn chưa được xác minh.",
        )
    if bill.status != "UNPAID":
        raise TrustPayError(
            status_code=409,
            code="BILL_ALREADY_PAID",
            message="Hóa đơn kỳ này đã được thanh toán trước đó.",
        )

    amount_vnd = int(bill.amount_vnd)
    if amount_vnd < 1 or amount_vnd > MAX_TRANSFER_VND:
        raise TrustPayError(
            status_code=422,
            code="OVER_LIMIT",
            message="Số tiền hóa đơn vượt quá hạn mức 5.000.000 đ mỗi lệnh.",
        )

    source_wallet = await _get_active_user_wallet(db, session_id)
    dest_wallet = (
        await db.execute(
            select(Wallet).where(
                Wallet.session_id == session_id,
                Wallet.id == merchant.settlement_wallet_id,
                Wallet.kind == "MERCHANT_SETTLEMENT",
                Wallet.status == "ACTIVE",
            )
        )
    ).scalar_one_or_none()
    if source_wallet is None or dest_wallet is None or source_wallet.id == dest_wallet.id:
        raise TrustPayError(
            status_code=403,
            code="PAYEE_NOT_ALLOWED",
            message="Ví thụ hưởng hóa đơn không hợp lệ trong phiên.",
        )

    draft_id = uuid4()
    expires_at = now + timedelta(seconds=DRAFT_TTL_SECONDS)
    snapshot = build_bill_snapshot(
        session_id=session_id,
        draft_id=draft_id,
        version=1,
        source_wallet_id=source_wallet.id,
        destination_wallet_id=dest_wallet.id,
        bill_id=bill.id,
        bill_version=int(bill.version),
        period_key=bill.period_key,
        merchant_id=merchant.id,
        merchant_version=int(merchant.version),
        merchant_display_name=merchant.display_name,
        amount_vnd=amount_vnd,
        note=cleaned_note,
    )
    snap_hash = sha256_canonical(snapshot)

    draft_row = TransactionDraft(
        session_id=session_id,
        id=draft_id,
        operation="PAY_BILL",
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
        operation="PAY_BILL",
        source_wallet_id=source_wallet.id,
        destination_wallet_id=dest_wallet.id,
        contact_id=None,
        contact_version=None,
        bill_id=bill.id,
        cart_id=None,
        merchant_id=merchant.id,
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
            safe_metadata={"operation": "PAY_BILL", "draftVersion": 1},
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


async def create_cinema_draft(
    db: AsyncSession,
    *,
    session_id: UUID,
    correlation_id: UUID,
    cart_id: UUID,
    cart_version: int,
    note: str = "",
) -> dict[str, Any]:
    cleaned_note = sanitize_user_text(note)[:140]

    # Pre-read merchant_id without lock so we acquire locks strictly in §4.1 order:
    # demo_sessions -> merchant -> cart -> catalog_items -> wallets.
    cart_merchant_id = (
        await db.execute(
            select(Cart.merchant_id).where(
                Cart.session_id == session_id,
                Cart.id == cart_id,
            )
        )
    ).scalar_one_or_none()
    if cart_merchant_id is None:
        raise TrustPayError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="Không tìm thấy giỏ vé trong phiên hiện tại.",
        )

    now = await _require_active_session_for_update(db, session_id)

    merchant = (
        await db.execute(
            select(Merchant)
            .where(
                Merchant.session_id == session_id,
                Merchant.id == cart_merchant_id,
            )
            .with_for_update(read=True)
        )
    ).scalar_one_or_none()
    if merchant is None or merchant.status != "ACTIVE" or not merchant.verified:
        raise TrustPayError(
            status_code=403,
            code="MERCHANT_UNVERIFIED",
            message="Rạp chiếu phim chưa được xác minh nên không thể tạo bản nháp.",
        )

    cart = (
        await db.execute(
            select(Cart)
            .where(
                Cart.session_id == session_id,
                Cart.id == cart_id,
            )
            .with_for_update(read=True)
        )
    ).scalar_one_or_none()
    if cart is None or cart.merchant_id != merchant.id:
        raise TrustPayError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="Không tìm thấy giỏ vé trong phiên hiện tại.",
        )
    if cart.status != "OPEN":
        raise TrustPayError(
            status_code=409,
            code="CART_ALREADY_CHECKED_OUT",
            message="Giỏ vé này đã được thanh toán hoặc đóng trước đó.",
        )
    if int(cart.version) != cart_version:
        raise TrustPayError(
            status_code=409,
            code="SNAPSHOT_CHANGED",
            message="Phiên bản giỏ vé đã thay đổi, vui lòng báo giá lại.",
        )

    cart_items = (
        await db.execute(
            select(CartItem)
            .where(
                CartItem.session_id == session_id,
                CartItem.cart_id == cart.id,
            )
            .order_by(CartItem.catalog_item_id.asc())
        )
    ).scalars().all()
    if not cart_items:
        raise TrustPayError(
            status_code=422,
            code="BUSINESS_VALIDATION_FAILED",
            message="Giỏ vé chưa có mục nào hợp lệ.",
        )

    item_ids = sorted(ci.catalog_item_id for ci in cart_items)
    catalog_rows = (
        await db.execute(
            select(CatalogItem)
            .where(
                CatalogItem.session_id == session_id,
                CatalogItem.merchant_id == merchant.id,
                CatalogItem.id.in_(item_ids),
            )
            .order_by(CatalogItem.id.asc())
            .with_for_update(read=True)
        )
    ).scalars().all()
    catalog_by_id = {row.id: row for row in catalog_rows}

    lines: list[dict[str, Any]] = []
    catalog_versions: dict[str, int] = {}
    computed_total = 0
    for ci in cart_items:
        cat = catalog_by_id.get(ci.catalog_item_id)
        if (
            cat is None
            or cat.status != "ACTIVE"
            or int(cat.unit_price_vnd) != int(ci.quoted_unit_price_vnd)
            or int(cat.version) != int(ci.catalog_version)
        ):
            raise TrustPayError(
                status_code=409,
                code="SNAPSHOT_CHANGED",
                message="Giá hoặc trạng thái danh mục rạp đã thay đổi, vui lòng báo giá lại.",
            )
        if ci.quantity < 1 or ci.quantity > 10:
            raise TrustPayError(
                status_code=422,
                code="BUSINESS_VALIDATION_FAILED",
                message="Số lượng mỗi mục vé phải từ 1 đến 10.",
            )
        unit_price = int(cat.unit_price_vnd)
        line_total = unit_price * int(ci.quantity)
        computed_total += line_total
        lines.append({
            "itemId": str(cat.id),
            "displayName": cat.display_name,
            "quantity": int(ci.quantity),
            "unitPriceVnd": unit_price,
            "lineTotalVnd": line_total,
        })
        catalog_versions[str(cat.id)] = int(cat.version)

    if computed_total != int(cart.total_vnd):
        raise TrustPayError(
            status_code=409,
            code="SNAPSHOT_CHANGED",
            message="Tổng tiền giỏ vé không còn khớp với giá niêm yết hiện tại.",
        )
    if computed_total < 1 or computed_total > MAX_TRANSFER_VND:
        raise TrustPayError(
            status_code=422,
            code="OVER_LIMIT",
            message="Tổng giỏ vé vượt quá hạn mức 5.000.000 đ mỗi lệnh.",
        )

    source_wallet = await _get_active_user_wallet(db, session_id)
    dest_wallet = (
        await db.execute(
            select(Wallet).where(
                Wallet.session_id == session_id,
                Wallet.id == merchant.settlement_wallet_id,
                Wallet.kind == "MERCHANT_SETTLEMENT",
                Wallet.status == "ACTIVE",
            )
        )
    ).scalar_one_or_none()
    if source_wallet is None or dest_wallet is None or source_wallet.id == dest_wallet.id:
        raise TrustPayError(
            status_code=403,
            code="PAYEE_NOT_ALLOWED",
            message="Ví thụ hưởng rạp phim không hợp lệ trong phiên.",
        )

    draft_id = uuid4()
    expires_at = now + timedelta(seconds=DRAFT_TTL_SECONDS)
    snapshot = build_cinema_snapshot(
        session_id=session_id,
        draft_id=draft_id,
        version=1,
        source_wallet_id=source_wallet.id,
        destination_wallet_id=dest_wallet.id,
        cart_id=cart.id,
        cart_version=int(cart.version),
        merchant_id=merchant.id,
        merchant_version=int(merchant.version),
        merchant_display_name=merchant.display_name,
        items=lines,
        catalog_versions=catalog_versions,
        total_vnd=computed_total,
        note=cleaned_note,
    )
    snap_hash = sha256_canonical(snapshot)

    draft_row = TransactionDraft(
        session_id=session_id,
        id=draft_id,
        operation="CINEMA_CHECKOUT",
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
        operation="CINEMA_CHECKOUT",
        source_wallet_id=source_wallet.id,
        destination_wallet_id=dest_wallet.id,
        contact_id=None,
        contact_version=None,
        bill_id=None,
        cart_id=cart.id,
        merchant_id=merchant.id,
        amount_vnd=computed_total,
        fee_vnd=FEE_VND,
        total_vnd=computed_total + FEE_VND,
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
            safe_metadata={"operation": "CINEMA_CHECKOUT", "draftVersion": 1},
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

    plan_impact, risk_signals = await _compute_draft_advisories(
        db,
        session_id=session_id,
        draft=draft,
        version_row=version_row,
        effective_status=effective_status,
    )
    dto = draft_dto_from_version(
        draft=draft,
        version_row=version_row,
        effective_status=effective_status,
        confirmation_pending=confirmation_pending,
        transaction_id=tx_id,
        plan_impact=plan_impact,
        risk_signals=risk_signals,
    )
    await db.rollback()
    return dto


async def patch_draft(
    db: AsyncSession,
    *,
    session_id: UUID,
    draft_id: UUID,
    expected_version: int,
    amount_vnd: int | None = None,
    contact_id: UUID | None = None,
    note: str | None = None,
    cart_items: Sequence[tuple[UUID, int]] | None = None,
) -> dict[str, Any]:
    if amount_vnd is None and contact_id is None and note is None and cart_items is None:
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
        # §4.1 lock order: session -> draft -> confirmation -> mandate -> registry
        now = await _require_active_session_for_update(db, session_id)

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

        if draft.operation == "TRANSFER":
            if cart_items is not None:
                raise TrustPayError(
                    status_code=422,
                    code="BUSINESS_VALIDATION_FAILED",
                    message="Trường cartItems không áp dụng cho bản nháp chuyển tiền.",
                )
        elif draft.operation == "PAY_BILL":
            if amount_vnd is not None or contact_id is not None or cart_items is not None:
                raise TrustPayError(
                    status_code=422,
                    code="BUSINESS_VALIDATION_FAILED",
                    message="Bản nháp hóa đơn chỉ cho phép chỉnh sửa ghi chú.",
                )
            if note is None:
                raise TrustPayError(
                    status_code=422,
                    code="BUSINESS_VALIDATION_FAILED",
                    message="Cần cung cấp ghi chú để cập nhật bản nháp hóa đơn.",
                )
        elif draft.operation == "CINEMA_CHECKOUT":
            if amount_vnd is not None or contact_id is not None:
                raise TrustPayError(
                    status_code=422,
                    code="BUSINESS_VALIDATION_FAILED",
                    message=(
                        "Bản nháp vé phim không cho phép đổi người nhận hoặc sửa trực tiếp số tiền."
                    ),
                )
        else:
            raise TrustPayError(
                status_code=422,
                code="BUSINESS_VALIDATION_FAILED",
                message="Loại giao dịch không hỗ trợ chỉnh sửa.",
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

        new_note = (
            current_ver_row.note
            if note is None
            else sanitize_user_text(note)[:140]
        )

        if draft.operation == "TRANSFER":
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
            next_contact_id: UUID | None = contact.id
            next_contact_version: int | None = contact.version
            next_bill_id: UUID | None = None
            next_cart_id: UUID | None = None
            next_merchant_id: UUID | None = None

        elif draft.operation == "PAY_BILL":
            assert current_ver_row.bill_id is not None and current_ver_row.merchant_id is not None
            bill = (
                await db.execute(
                    select(Bill)
                    .where(
                        Bill.session_id == session_id,
                        Bill.id == current_ver_row.bill_id,
                    )
                    .with_for_update(read=True)
                )
            ).scalar_one_or_none()
            merchant = (
                await db.execute(
                    select(Merchant)
                    .where(
                        Merchant.session_id == session_id,
                        Merchant.id == current_ver_row.merchant_id,
                    )
                    .with_for_update(read=True)
                )
            ).scalar_one_or_none()
            if merchant is None or merchant.status != "ACTIVE" or not merchant.verified:
                raise TrustPayError(
                    status_code=403,
                    code="MERCHANT_UNVERIFIED",
                    message="Đơn vị cung cấp hóa đơn chưa được xác minh.",
                )
            if bill is None:
                raise TrustPayError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="Không tìm thấy hóa đơn.",
                )
            if bill.status != "UNPAID":
                raise TrustPayError(
                    status_code=409,
                    code="BILL_ALREADY_PAID",
                    message="Hóa đơn kỳ này đã được thanh toán trước đó.",
                )
            if (
                int(bill.version) != current_ver_row.snapshot_data.get("billVersion")
                or int(bill.amount_vnd) != current_ver_row.amount_vnd
                or int(merchant.version) != current_ver_row.snapshot_data.get("merchantVersion")
            ):
                raise TrustPayError(
                    status_code=409,
                    code="SNAPSHOT_CHANGED",
                    message="Thông tin hóa đơn đã thay đổi, vui lòng tạo bản nháp mới.",
                )

            dest_wallet = (
                await db.execute(
                    select(Wallet).where(
                        Wallet.session_id == session_id,
                        Wallet.id == merchant.settlement_wallet_id,
                        Wallet.kind == "MERCHANT_SETTLEMENT",
                        Wallet.status == "ACTIVE",
                    )
                )
            ).scalar_one_or_none()
            if dest_wallet is None or dest_wallet.id == current_ver_row.source_wallet_id:
                raise TrustPayError(
                    status_code=403,
                    code="PAYEE_NOT_ALLOWED",
                    message="Ví thụ hưởng hóa đơn không hợp lệ trong phiên.",
                )

            now = await clock.db_clock(db)
            if draft.status == "EXPIRED" or draft.expires_at <= now:
                raise TrustPayError(
                    status_code=409,
                    code="DRAFT_EXPIRED",
                    message="Bản nháp đã hết hạn.",
                )

            new_amount = int(bill.amount_vnd)
            candidate_same_ver = build_bill_snapshot(
                session_id=session_id,
                draft_id=draft.id,
                version=draft.current_version,
                source_wallet_id=current_ver_row.source_wallet_id,
                destination_wallet_id=dest_wallet.id,
                bill_id=bill.id,
                bill_version=int(bill.version),
                period_key=bill.period_key,
                merchant_id=merchant.id,
                merchant_version=int(merchant.version),
                merchant_display_name=merchant.display_name,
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
            next_snapshot = build_bill_snapshot(
                session_id=session_id,
                draft_id=draft.id,
                version=next_version,
                source_wallet_id=current_ver_row.source_wallet_id,
                destination_wallet_id=dest_wallet.id,
                bill_id=bill.id,
                bill_version=int(bill.version),
                period_key=bill.period_key,
                merchant_id=merchant.id,
                merchant_version=int(merchant.version),
                merchant_display_name=merchant.display_name,
                amount_vnd=new_amount,
                note=new_note,
            )
            next_contact_id = None
            next_contact_version = None
            next_bill_id = bill.id
            next_cart_id = None
            next_merchant_id = merchant.id

        else:  # CINEMA_CHECKOUT
            assert current_ver_row.cart_id is not None and current_ver_row.merchant_id is not None
            merchant = (
                await db.execute(
                    select(Merchant)
                    .where(
                        Merchant.session_id == session_id,
                        Merchant.id == current_ver_row.merchant_id,
                    )
                    .with_for_update(read=True)
                )
            ).scalar_one_or_none()
            if merchant is None or merchant.status != "ACTIVE" or not merchant.verified:
                raise TrustPayError(
                    status_code=403,
                    code="MERCHANT_UNVERIFIED",
                    message="Rạp chiếu phim chưa được xác minh.",
                )

            cart = (
                await db.execute(
                    select(Cart)
                    .where(
                        Cart.session_id == session_id,
                        Cart.id == current_ver_row.cart_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if cart is None:
                raise TrustPayError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="Không tìm thấy giỏ vé.",
                )
            if cart.status != "OPEN":
                raise TrustPayError(
                    status_code=409,
                    code="CART_ALREADY_CHECKED_OUT",
                    message="Giỏ vé này đã được thanh toán trước đó.",
                )
            if (
                int(cart.version) != current_ver_row.snapshot_data.get("cartVersion")
                or int(merchant.version) != current_ver_row.snapshot_data.get("merchantVersion")
            ):
                raise TrustPayError(
                    status_code=409,
                    code="SNAPSHOT_CHANGED",
                    message="Thông tin giỏ vé đã thay đổi, vui lòng báo giá lại.",
                )

            snap_items = current_ver_row.snapshot_data["display"]["operationDetails"]["items"]
            snap_by_id = {UUID(item["itemId"]): item for item in snap_items}
            snap_cat_versions = current_ver_row.snapshot_data.get("catalogVersions", {})
            expected_ids = sorted(snap_by_id.keys())

            if cart_items is not None:
                req_ids = [item_id for item_id, _ in cart_items]
                if len(req_ids) != len(set(req_ids)) or set(req_ids) != set(expected_ids):
                    raise TrustPayError(
                        status_code=422,
                        code="BUSINESS_VALIDATION_FAILED",
                        message="Danh sách cartItems phải khớp đúng các mục hiện hành trong giỏ.",
                    )
                qty_by_id: dict[UUID, int] = {}
                for item_id, qty in cart_items:
                    if type(qty) is not int or qty < 1 or qty > 10:
                        raise TrustPayError(
                            status_code=422,
                            code="BUSINESS_VALIDATION_FAILED",
                            message="Số lượng mỗi mục phải từ 1 đến 10.",
                        )
                    qty_by_id[item_id] = qty
            else:
                qty_by_id = {iid: int(snap_by_id[iid]["quantity"]) for iid in expected_ids}

            catalog_rows = (
                await db.execute(
                    select(CatalogItem)
                    .where(
                        CatalogItem.session_id == session_id,
                        CatalogItem.merchant_id == merchant.id,
                        CatalogItem.id.in_(expected_ids),
                    )
                    .order_by(CatalogItem.id.asc())
                    .with_for_update(read=True)
                )
            ).scalars().all()
            catalog_by_id = {row.id: row for row in catalog_rows}

            lines: list[dict[str, Any]] = []
            catalog_versions: dict[str, int] = {}
            new_total_vnd = 0
            for iid in expected_ids:
                cat = catalog_by_id.get(iid)
                orig_line = snap_by_id[iid]
                if (
                    cat is None
                    or cat.status != "ACTIVE"
                    or int(cat.unit_price_vnd) != int(orig_line["unitPriceVnd"])
                    or int(cat.version) != int(snap_cat_versions.get(str(iid), -1))
                ):
                    raise TrustPayError(
                        status_code=409,
                        code="SNAPSHOT_CHANGED",
                        message="Giá hoặc phiên bản danh mục vé đã thay đổi.",
                    )
                qty = qty_by_id[iid]
                unit_price = int(cat.unit_price_vnd)
                line_total = unit_price * qty
                new_total_vnd += line_total
                lines.append({
                    "itemId": str(iid),
                    "displayName": cat.display_name,
                    "quantity": qty,
                    "unitPriceVnd": unit_price,
                    "lineTotalVnd": line_total,
                })
                catalog_versions[str(iid)] = int(cat.version)

            if new_total_vnd < 1 or new_total_vnd > MAX_TRANSFER_VND:
                raise TrustPayError(
                    status_code=422,
                    code="OVER_LIMIT",
                    message="Tổng tiền giỏ vé vượt quá hạn mức 5.000.000 đ mỗi lệnh.",
                )

            dest_wallet = (
                await db.execute(
                    select(Wallet).where(
                        Wallet.session_id == session_id,
                        Wallet.id == merchant.settlement_wallet_id,
                        Wallet.kind == "MERCHANT_SETTLEMENT",
                        Wallet.status == "ACTIVE",
                    )
                )
            ).scalar_one_or_none()
            if dest_wallet is None or dest_wallet.id == current_ver_row.source_wallet_id:
                raise TrustPayError(
                    status_code=403,
                    code="PAYEE_NOT_ALLOWED",
                    message="Ví thụ hưởng rạp phim không hợp lệ trong phiên.",
                )

            now = await clock.db_clock(db)
            if draft.status == "EXPIRED" or draft.expires_at <= now:
                raise TrustPayError(
                    status_code=409,
                    code="DRAFT_EXPIRED",
                    message="Bản nháp đã hết hạn.",
                )

            cart_rows = (
                await db.execute(
                    select(CartItem).where(
                        CartItem.session_id == session_id,
                        CartItem.cart_id == cart.id,
                    )
                )
            ).scalars().all()
            cart_item_by_cat = {ci.catalog_item_id: ci for ci in cart_rows}
            if set(cart_item_by_cat.keys()) != set(expected_ids):
                raise TrustPayError(
                    status_code=409,
                    code="SNAPSHOT_CHANGED",
                    message="Thành phần giỏ vé hiện tại đã thay đổi.",
                )

            cart_qty_changed = any(
                int(cart_item_by_cat[iid].quantity) != qty_by_id[iid] for iid in expected_ids
            )
            effective_cart_version = int(cart.version)
            if cart_qty_changed:
                for iid in expected_ids:
                    ci = cart_item_by_cat[iid]
                    ci.quantity = qty_by_id[iid]
                effective_cart_version += 1
                cart.version = effective_cart_version
                cart.total_vnd = new_total_vnd
                cart.updated_at = now

            candidate_same_ver = build_cinema_snapshot(
                session_id=session_id,
                draft_id=draft.id,
                version=draft.current_version,
                source_wallet_id=current_ver_row.source_wallet_id,
                destination_wallet_id=dest_wallet.id,
                cart_id=cart.id,
                cart_version=effective_cart_version,
                merchant_id=merchant.id,
                merchant_version=int(merchant.version),
                merchant_display_name=merchant.display_name,
                items=lines,
                catalog_versions=catalog_versions,
                total_vnd=new_total_vnd,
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
            next_snapshot = build_cinema_snapshot(
                session_id=session_id,
                draft_id=draft.id,
                version=next_version,
                source_wallet_id=current_ver_row.source_wallet_id,
                destination_wallet_id=dest_wallet.id,
                cart_id=cart.id,
                cart_version=effective_cart_version,
                merchant_id=merchant.id,
                merchant_version=int(merchant.version),
                merchant_display_name=merchant.display_name,
                items=lines,
                catalog_versions=catalog_versions,
                total_vnd=new_total_vnd,
                note=new_note,
            )
            new_amount = new_total_vnd
            next_contact_id = None
            next_contact_version = None
            next_bill_id = None
            next_cart_id = cart.id
            next_merchant_id = merchant.id

        next_hash = sha256_canonical(next_snapshot)
        new_version_row = DraftVersion(
            session_id=session_id,
            draft_id=draft.id,
            version=next_version,
            operation=draft.operation,
            source_wallet_id=current_ver_row.source_wallet_id,
            destination_wallet_id=dest_wallet.id,
            contact_id=next_contact_id,
            contact_version=next_contact_version,
            bill_id=next_bill_id,
            cart_id=next_cart_id,
            merchant_id=next_merchant_id,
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
                safe_metadata={"operation": draft.operation, "draftVersion": next_version},
                created_at=now,
            )
        )
        await db.flush()

        plan_impact, risk_signals = await _compute_draft_advisories(
            db,
            session_id=session_id,
            draft=draft,
            version_row=new_version_row,
            effective_status=draft.status,
        )
        return draft_dto_from_version(
            draft=draft,
            version_row=new_version_row,
            effective_status=draft.status,
            confirmation_pending=False,
            transaction_id=None,
            plan_impact=plan_impact,
            risk_signals=risk_signals,
        )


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
    return await patch_draft(
        db,
        session_id=session_id,
        draft_id=draft_id,
        expected_version=expected_version,
        amount_vnd=amount_vnd,
        contact_id=contact_id,
        note=note,
    )


async def cancel_draft(
    db: AsyncSession,
    *,
    session_id: UUID,
    draft_id: UUID,
    expected_version: int,
) -> dict[str, Any]:
    async with db.begin():
        now = await _require_active_session_for_update(db, session_id)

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
