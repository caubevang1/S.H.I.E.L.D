from __future__ import annotations

from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import TrustPayError
from app.modules.agentshield.mandate import (
    decode_signed_cursor,
    encode_signed_cursor,
    format_utc_datetime,
    parse_idempotency_key_digest,
)
from app.modules.transaction.models import ConfirmationRequest, Receipt, Transaction


async def get_confirmation_status(
    db: AsyncSession,
    *,
    session_id: UUID,
    operation: str,
    raw_idempotency_key: str | None,
) -> dict[str, Any]:
    key_digest = parse_idempotency_key_digest(raw_idempotency_key)
    req = (
        await db.execute(
            select(ConfirmationRequest).where(
                ConfirmationRequest.session_id == session_id,
                ConfirmationRequest.operation == operation,
                ConfirmationRequest.key_digest == key_digest,
            )
        )
    ).scalar_one_or_none()
    if req is None:
        await db.rollback()
        raise TrustPayError(
            status_code=404,
            code="CONFIRMATION_NOT_FOUND",
            message="Không tìm thấy bản ghi xác nhận theo khóa đã cung cấp.",
        )

    receipt_data: dict[str, Any] | None = None
    tx_id: UUID | None = None
    if req.status == "SUCCEEDED":
        row = (
            await db.execute(
                select(Transaction.id, Receipt.display_data)
                .join(
                    Receipt,
                    (Receipt.session_id == Transaction.session_id)
                    & (Receipt.transaction_id == Transaction.id),
                )
                .where(
                    Transaction.session_id == session_id,
                    Transaction.request_id == req.id,
                )
            )
        ).first()
        if row is None:
            await db.rollback()
            raise TrustPayError(
                status_code=503,
                code="CONFIRMATION_OUTCOME_UNAVAILABLE",
                message="Chưa xác minh được biên nhận giao dịch.",
            )
        tx_id, receipt_data = row[0], row[1]

    res = {
        "operation": req.operation,
        "draftId": str(req.draft_id),
        "draftVersion": req.draft_version,
        "status": req.status,
        "transactionId": str(tx_id) if tx_id is not None else None,
        "reasonCode": req.reason_code,
        "receipt": receipt_data,
    }
    await db.rollback()
    return res


async def get_transaction_detail(
    db: AsyncSession,
    *,
    session_id: UUID,
    transaction_id: UUID,
) -> dict[str, Any]:
    row = (
        await db.execute(
            select(Transaction.id, Receipt.display_data)
            .join(
                Receipt,
                (Receipt.session_id == Transaction.session_id)
                & (Receipt.transaction_id == Transaction.id),
            )
            .where(
                Transaction.session_id == session_id,
                Transaction.id == transaction_id,
            )
        )
    ).first()
    await db.rollback()
    if row is None:
        raise TrustPayError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="Không tìm thấy giao dịch trong phiên hiện tại.",
        )
    return {
        "transactionId": str(row[0]),
        "status": "SUCCEEDED",
        "receipt": row[1],
    }


async def list_transactions(
    db: AsyncSession,
    *,
    signing_key: str,
    session_id: UUID,
    limit: int,
    cursor: str | None,
    operation: str | None,
    from_dt: datetime | None,
    to_dt: datetime | None,
) -> dict[str, Any]:
    filters = {
        "operation": operation or "",
        "from": format_utc_datetime(from_dt) if from_dt else "",
        "to": format_utc_datetime(to_dt) if to_dt else "",
    }
    cursor_pair: tuple[datetime, UUID] | None = None
    if cursor is not None:
        cursor_pair = decode_signed_cursor(
            signing_key=signing_key,
            cursor=cursor,
            session_id=session_id,
            endpoint="transactions",
            filters=filters,
        )

    stmt = (
        select(Transaction, Receipt.display_data)
        .join(
            Receipt,
            (Receipt.session_id == Transaction.session_id)
            & (Receipt.transaction_id == Transaction.id),
        )
        .where(Transaction.session_id == session_id)
    )
    if operation is not None:
        stmt = stmt.where(Transaction.operation == operation)
    if from_dt is not None:
        stmt = stmt.where(Transaction.committed_at >= from_dt)
    if to_dt is not None:
        stmt = stmt.where(Transaction.committed_at < to_dt)
    if cursor_pair is not None:
        c_ts, c_id = cursor_pair
        stmt = stmt.where(
            or_(
                Transaction.committed_at < c_ts,
                and_(Transaction.committed_at == c_ts, Transaction.id < c_id),
            )
        )

    stmt = stmt.order_by(Transaction.committed_at.desc(), Transaction.id.desc()).limit(limit + 1)
    raw_rows = (await db.execute(stmt)).all()

    has_more = len(raw_rows) > limit
    page_rows = [
        (cast(Transaction, r[0]), cast(dict[str, Any], r[1]))
        for r in raw_rows[:limit]
    ]
    next_cursor: str | None = None
    if has_more and page_rows:
        last_tx = page_rows[-1][0]
        next_cursor = encode_signed_cursor(
            signing_key=signing_key,
            session_id=session_id,
            endpoint="transactions",
            filters=filters,
            ts=last_tx.committed_at,
            row_id=last_tx.id,
        )

    items = [
        {
            "transactionId": str(tx.id),
            "draftId": str(tx.draft_id),
            "operation": tx.operation,
            "status": "SUCCEEDED",
            "recipientDisplayName": str(
                display_data.get("recipient", {}).get("displayName", "Người nhận")
            ),
            "totalVnd": int(tx.total_vnd),
            "currency": tx.currency,
            "committedAt": format_utc_datetime(tx.committed_at),
        }
        for tx, display_data in page_rows
    ]
    await db.rollback()
    return {
        "items": items,
        "page": {
            "limit": limit,
            "hasMore": has_more,
            "nextCursor": next_cursor,
        },
    }
