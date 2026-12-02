from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.errors import SafeErrorDetail, TrustPayError
from app.modules.agentshield.mandate import format_utc_datetime
from app.modules.registry.models import Bill, Merchant
from app.modules.shared.constants import CURRENCY_VND
from app.modules.transaction.models import Receipt, Transaction
from app.modules.wallet.models import P2PIncomingTransfer, Wallet, WalletTopup

MIN_TOPUP_VND = 10_000
MAX_TOPUP_VND = 50_000_000


@dataclass(frozen=True, slots=True)
class WalletSummaryDto:
    wallet_id: UUID
    balance_vnd: int
    currency: str


async def get_user_wallet(db: AsyncSession, *, session_id: UUID) -> WalletSummaryDto:
    stmt = select(Wallet).where(
        Wallet.session_id == session_id,
        Wallet.kind == "USER",
        Wallet.status == "ACTIVE",
    )
    wallet = (await db.execute(stmt)).scalar_one_or_none()
    if wallet is None:
        raise TrustPayError(
            status_code=503,
            code="API_UNAVAILABLE",
            message="Không thể đọc dữ liệu ví của tài khoản hiện tại.",
        )
    return WalletSummaryDto(
        wallet_id=wallet.id,
        balance_vnd=int(wallet.balance_vnd),
        currency=CURRENCY_VND,
    )


async def topup_user_wallet(
    db: AsyncSession,
    *,
    session_id: UUID,
    amount_vnd: int,
    note: str = "",
) -> dict[str, Any]:
    if type(amount_vnd) is not int or not (MIN_TOPUP_VND <= amount_vnd <= MAX_TOPUP_VND):
        raise TrustPayError(
            status_code=422,
            code="BUSINESS_VALIDATION_FAILED",
            message="Số tiền nạp phải từ 10.000 đ đến 50.000.000 đ.",
            details=[SafeErrorDetail(field="amountVnd", issue="OUT_OF_RANGE")],
        )
    clean_note = " ".join(note.strip().split())[:140]
    topup_id = uuid4()

    async with db.begin():
        wallet = (
            await db.execute(
                select(Wallet)
                .where(
                    Wallet.session_id == session_id,
                    Wallet.kind == "USER",
                    Wallet.status == "ACTIVE",
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if wallet is None:
            raise TrustPayError(
                status_code=503,
                code="API_UNAVAILABLE",
                message="Không tìm thấy ví đang hoạt động.",
            )
        now = await clock.db_clock(db)
        wallet.balance_vnd = int(wallet.balance_vnd) + amount_vnd
        wallet.version = int(wallet.version) + 1
        new_balance = int(wallet.balance_vnd)
        db.add(
            WalletTopup(
                id=topup_id,
                session_id=session_id,
                wallet_id=wallet.id,
                amount_vnd=amount_vnd,
                balance_after_vnd=new_balance,
                note=clean_note or "Nạp tiền vào ví",
                created_at=now,
            )
        )

    return {
        "topupId": str(topup_id),
        "walletId": str(wallet.id),
        "amountVnd": amount_vnd,
        "balanceVnd": new_balance,
        "currency": CURRENCY_VND,
        "note": clean_note or "Nạp tiền vào ví",
        "createdAt": format_utc_datetime(now),
    }


async def list_user_bills(db: AsyncSession, *, session_id: UUID) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(Bill, Merchant.display_name)
            .join(
                Merchant,
                (Merchant.session_id == Bill.session_id) & (Merchant.id == Bill.merchant_id),
            )
            .where(Bill.session_id == session_id)
            .order_by(Bill.period_key.desc(), Bill.id.asc())
        )
    ).all()
    result_bills: list[dict[str, Any]] = []
    for bill, merchant_name in rows:
        result_bills.append({
            "billId": str(bill.id),
            "merchantName": merchant_name,
            "periodKey": bill.period_key,
            "amountVnd": int(bill.amount_vnd),
            "status": bill.status,
            "paidAt": format_utc_datetime(bill.paid_at) if bill.paid_at is not None else None,
        })
    await db.rollback()
    return result_bills


async def list_wallet_activity(
    db: AsyncSession,
    *,
    session_id: UUID,
    limit: int = 50,
) -> list[dict[str, Any]]:
    outgoing_rows = (
        await db.execute(
            select(Transaction, Receipt.display_data)
            .join(
                Receipt,
                (Receipt.session_id == Transaction.session_id)
                & (Receipt.transaction_id == Transaction.id),
            )
            .where(Transaction.session_id == session_id)
            .order_by(Transaction.committed_at.desc(), Transaction.id.desc())
            .limit(limit)
        )
    ).all()

    incoming_rows = (
        await db.execute(
            select(P2PIncomingTransfer)
            .where(P2PIncomingTransfer.recipient_session_id == session_id)
            .order_by(P2PIncomingTransfer.committed_at.desc(), P2PIncomingTransfer.id.desc())
            .limit(limit)
        )
    ).scalars().all()

    topup_rows = (
        await db.execute(
            select(WalletTopup)
            .where(WalletTopup.session_id == session_id)
            .order_by(WalletTopup.created_at.desc(), WalletTopup.id.desc())
            .limit(limit)
        )
    ).scalars().all()
    combined: list[tuple[Any, str, dict[str, Any]]] = []
    for row in outgoing_rows:
        tx = cast(Transaction, row[0])
        display_data = cast(dict[str, Any], row[1])
        combined.append((
            tx.committed_at,
            str(tx.id),
            {
                "id": str(tx.id),
                "transactionId": str(tx.id),
                "direction": "OUTGOING",
                "operation": tx.operation,
                "counterpartyName": str(
                    display_data.get("recipient", {}).get("displayName", "Người nhận")
                ),
                "amountVnd": int(tx.total_vnd),
                "currency": CURRENCY_VND,
                "note": str(display_data.get("note") or ""),
                "status": "SUCCEEDED",
                "occurredAt": format_utc_datetime(tx.committed_at),
            },
        ))

    for inc in incoming_rows:
        combined.append((
            inc.committed_at,
            str(inc.id),
            {
                "id": str(inc.id),
                "transactionId": None,
                "direction": "INCOMING",
                "operation": "TRANSFER",
                "counterpartyName": inc.sender_display_name,
                "amountVnd": int(inc.amount_vnd),
                "currency": CURRENCY_VND,
                "note": inc.note,
                "status": "SUCCEEDED",
                "occurredAt": format_utc_datetime(inc.committed_at),
            },
        ))

    for topup in topup_rows:
        combined.append((
            topup.created_at,
            str(topup.id),
            {
                "id": str(topup.id),
                "transactionId": None,
                "direction": "TOPUP",
                "operation": "TOPUP",
                "counterpartyName": "Nạp tiền vào ví",
                "amountVnd": int(topup.amount_vnd),
                "currency": CURRENCY_VND,
                "note": topup.note,
                "status": "SUCCEEDED",
                "occurredAt": format_utc_datetime(topup.created_at),
            },
        ))

    await db.rollback()
    combined.sort(key=lambda entry: (entry[0], entry[1]), reverse=True)
    return [item for _, _, item in combined[:limit]]
