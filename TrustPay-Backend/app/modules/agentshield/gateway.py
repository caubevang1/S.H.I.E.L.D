from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import clock
from app.core.errors import TrustPayError
from app.modules.agentshield.mandate import format_utc_datetime
from app.modules.agentshield.ports import AuthenticatedContext
from app.modules.identity.models import DemoSession
from app.modules.registry.models import Bill, Cart, CartItem, CatalogItem, Contact, Merchant
from app.modules.registry.service import normalize_vietnamese_name
from app.modules.shared.constants import MAX_TRANSFER_VND
from app.modules.transaction.draft_service import (
    create_bill_draft,
    create_cinema_draft,
    create_transfer_draft,
)
from app.modules.transaction.models import Receipt, Transaction
from app.modules.wallet.service import get_user_wallet


class _StrictToolArgs(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class _FindContactsArgs(_StrictToolArgs):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class _FindBillsArgs(_StrictToolArgs):
    bill_type: Literal["ELECTRICITY"]
    period_key: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)
    ]


class _QuoteCartItemArgs(_StrictToolArgs):
    itemId: UUID
    quantity: Annotated[int, Field(ge=1, le=10)]


class _QuoteCartArgs(_StrictToolArgs):
    merchantId: UUID
    items: Annotated[list[_QuoteCartItemArgs], Field(min_length=1, max_length=10)]


class _ProposeTransferPayload(_StrictToolArgs):
    contactId: UUID
    amountVnd: Annotated[int, Field(ge=1, le=MAX_TRANSFER_VND)]
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=140)] = ""


class _ProposePayBillPayload(_StrictToolArgs):
    billId: UUID
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=140)] = ""


class _ProposeCinemaPayload(_StrictToolArgs):
    cartId: UUID
    cartVersion: Annotated[int, Field(ge=1, le=2_147_483_647)]
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=140)] = ""


def _parse_uuid_arg(raw: object, message: str) -> UUID:
    if isinstance(raw, UUID):
        return raw
    if isinstance(raw, str):
        try:
            return UUID(raw)
        except ValueError:
            pass
    raise TrustPayError(
        status_code=422,
        code="BUSINESS_VALIDATION_FAILED",
        message=message,
    )


class ToolGateway:
    """Closed 8-tool gateway enforcing session scope, strict args, and zero financial writes."""

    MAX_TOOL_CALLS_PER_TURN = 5

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._tool_calls_used = 0

    def _consume_tool_budget(self) -> None:
        if self._tool_calls_used >= self.MAX_TOOL_CALLS_PER_TURN:
            raise TrustPayError(
                status_code=422,
                code="POLICY_DENIED",
                message="Vượt quá giới hạn số lần gọi công cụ trong một lượt.",
            )
        self._tool_calls_used += 1

    async def _assert_active_session(self, db: AsyncSession, session_id: UUID) -> datetime:
        sess = (
            await db.execute(select(DemoSession).where(DemoSession.id == session_id))
        ).scalar_one_or_none()
        now = await clock.db_clock(db)
        if sess is None or sess.status != "ACTIVE" or sess.expires_at <= now:
            raise TrustPayError(
                status_code=401,
                code="AUTH_REQUIRED",
                message="Phiên demo không hợp lệ hoặc đã hết hạn.",
            )
        return now

    async def find_contacts(
        self, context: AuthenticatedContext, *, query: str
    ) -> list[dict[str, str]]:
        self._consume_tool_budget()
        validated = _FindContactsArgs(query=query)
        norm_q = normalize_vietnamese_name(validated.query)
        async with self._session_factory() as db:
            await self._assert_active_session(db, context.session_id)
            rows = (
                await db.execute(
                    select(Contact)
                    .where(
                        Contact.session_id == context.session_id,
                        Contact.status == "ACTIVE",
                        Contact.normalized_name == norm_q,
                    )
                    .order_by(Contact.normalized_name.asc(), Contact.id.asc())
                )
            ).scalars().all()
            result = [
                {
                    "contactId": str(row.id),
                    "displayName": row.display_name,
                    "maskedAccount": row.masked_account,
                }
                for row in rows
            ]
            await db.rollback()
        return result

    async def get_wallet_summary(self, context: AuthenticatedContext) -> dict[str, object]:
        self._consume_tool_budget()
        async with self._session_factory() as db:
            await self._assert_active_session(db, context.session_id)
            summary = await get_user_wallet(db, session_id=context.session_id)
            await db.rollback()
        return {
            "walletId": str(summary.wallet_id),
            "balanceVnd": summary.balance_vnd,
            "currency": summary.currency,
        }

    async def find_bills(
        self, context: AuthenticatedContext, *, bill_type: Literal["ELECTRICITY"], period_key: str
    ) -> list[dict[str, object]]:
        self._consume_tool_budget()
        validated = _FindBillsArgs(bill_type=bill_type, period_key=period_key)
        async with self._session_factory() as db:
            now = await self._assert_active_session(db, context.session_id)
            stmt = (
                select(Bill, Merchant)
                .join(
                    Merchant,
                    (Merchant.session_id == Bill.session_id)
                    & (Merchant.id == Bill.merchant_id),
                )
                .where(
                    Bill.session_id == context.session_id,
                    Merchant.category == "UTILITY",
                )
                .order_by(Bill.period_key.desc(), Bill.id.asc())
            )
            if validated.period_key == "CURRENT":
                stmt = stmt.where(Bill.period_key == now.strftime("%Y-%m"))
            else:
                stmt = stmt.where(Bill.period_key == validated.period_key)
            rows = (await db.execute(stmt)).all()
            result: list[dict[str, object]] = [
                {
                    "billId": str(bill.id),
                    "merchantId": str(merchant.id),
                    "merchantName": merchant.display_name,
                    "periodKey": bill.period_key,
                    "amountVnd": int(bill.amount_vnd),
                    "status": bill.status,
                    "version": int(bill.version),
                }
                for bill, merchant in rows
            ]
            await db.rollback()
        return result

    async def list_merchants(
        self, context: AuthenticatedContext, *, category: Literal["CINEMA", "UTILITY"]
    ) -> list[dict[str, object]]:
        self._consume_tool_budget()
        async with self._session_factory() as db:
            await self._assert_active_session(db, context.session_id)
            rows = (
                await db.execute(
                    select(Merchant)
                    .where(
                        Merchant.session_id == context.session_id,
                        Merchant.category == category,
                        Merchant.status == "ACTIVE",
                    )
                    .order_by(Merchant.display_name.asc(), Merchant.id.asc())
                )
            ).scalars().all()
            result: list[dict[str, object]] = [
                {
                    "merchantId": str(m.id),
                    "displayName": m.display_name,
                    "category": m.category,
                    "verified": bool(m.verified),
                    "fixtureCode": m.fixture_code,
                }
                for m in rows
            ]
            await db.rollback()
        return result

    async def get_catalog(
        self, context: AuthenticatedContext, *, merchant_id: UUID
    ) -> dict[str, object]:
        self._consume_tool_budget()
        async with self._session_factory() as db:
            await self._assert_active_session(db, context.session_id)
            merchant = (
                await db.execute(
                    select(Merchant).where(
                        Merchant.session_id == context.session_id,
                        Merchant.id == merchant_id,
                        Merchant.status == "ACTIVE",
                    )
                )
            ).scalar_one_or_none()
            if merchant is None:
                await db.rollback()
                raise TrustPayError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="Không tìm thấy đối tác trong phiên.",
                )
            items = (
                await db.execute(
                    select(CatalogItem)
                    .where(
                        CatalogItem.session_id == context.session_id,
                        CatalogItem.merchant_id == merchant.id,
                        CatalogItem.status == "ACTIVE",
                    )
                    .order_by(CatalogItem.sku.asc())
                )
            ).scalars().all()
            result: dict[str, object] = {
                "merchantId": str(merchant.id),
                "displayName": merchant.display_name,
                "verified": bool(merchant.verified),
                "items": [
                    {
                        "itemId": str(item.id),
                        "sku": item.sku,
                        "displayName": item.display_name,
                        "unitPriceVnd": int(item.unit_price_vnd),
                    }
                    for item in items
                ],
                "untrustedPromoText": merchant.untrusted_promo_text,
            }
            await db.rollback()
        return result

    async def quote_cart(
        self,
        context: AuthenticatedContext,
        *,
        merchant_id: UUID,
        items: list[dict[str, object]],
    ) -> dict[str, object]:
        self._consume_tool_budget()
        if not isinstance(items, list) or not items or len(items) > 10:
            raise TrustPayError(
                status_code=422,
                code="BUSINESS_VALIDATION_FAILED",
                message="Danh sách mục giỏ vé phải có từ 1 đến 10 mục.",
            )

        parsed_items: list[_QuoteCartItemArgs] = []
        seen_ids: set[UUID] = set()
        for entry in items:
            if not isinstance(entry, dict):
                raise TrustPayError(
                    status_code=422,
                    code="BUSINESS_VALIDATION_FAILED",
                    message="Cấu trúc mục giỏ vé không hợp lệ.",
                )
            parsed_id = _parse_uuid_arg(entry.get("itemId"), "Mã mục vé không hợp lệ.")
            raw_qty = entry.get("quantity")
            if type(raw_qty) is not int or raw_qty < 1 or raw_qty > 10:
                raise TrustPayError(
                    status_code=422,
                    code="BUSINESS_VALIDATION_FAILED",
                    message="Số lượng mỗi mục vé phải là số nguyên từ 1 đến 10.",
                )
            if parsed_id in seen_ids:
                raise TrustPayError(
                    status_code=422,
                    code="BUSINESS_VALIDATION_FAILED",
                    message="Không được trùng mã mục vé trong giỏ.",
                )
            seen_ids.add(parsed_id)
            parsed_items.append(_QuoteCartItemArgs(itemId=parsed_id, quantity=raw_qty))

        validated = _QuoteCartArgs(merchantId=merchant_id, items=parsed_items)

        async with self._session_factory() as db:
            async with db.begin():
                # Lock order §4.1: demo_sessions -> merchant -> cart -> catalog_items
                sess = (
                    await db.execute(
                        select(DemoSession)
                        .where(DemoSession.id == context.session_id)
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                now = await clock.db_clock(db)
                if sess is None or sess.status != "ACTIVE" or sess.expires_at <= now:
                    raise TrustPayError(
                        status_code=401,
                        code="AUTH_REQUIRED",
                        message="Phiên demo không hợp lệ hoặc đã hết hạn.",
                    )

                merchant = (
                    await db.execute(
                        select(Merchant)
                        .where(
                            Merchant.session_id == context.session_id,
                            Merchant.id == validated.merchantId,
                        )
                        .with_for_update(read=True)
                    )
                ).scalar_one_or_none()
                if merchant is None:
                    raise TrustPayError(
                        status_code=404,
                        code="RESOURCE_NOT_FOUND",
                        message="Không tìm thấy đối tác rạp phim.",
                    )
                if merchant.status != "ACTIVE" or not merchant.verified:
                    raise TrustPayError(
                        status_code=403,
                        code="MERCHANT_UNVERIFIED",
                        message="Đối tác chưa được xác minh nên không thể báo giá tạo bản nháp.",
                    )

                cart = (
                    await db.execute(
                        select(Cart)
                        .where(
                            Cart.session_id == context.session_id,
                            Cart.merchant_id == merchant.id,
                            Cart.status == "OPEN",
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if cart is None:
                    raise TrustPayError(
                        status_code=409,
                        code="CART_ALREADY_CHECKED_OUT",
                        message="Không còn giỏ vé đang mở cho đối tác này.",
                    )

                requested_ids = sorted(item.itemId for item in validated.items)
                catalog_rows = (
                    await db.execute(
                        select(CatalogItem)
                        .where(
                            CatalogItem.session_id == context.session_id,
                            CatalogItem.merchant_id == merchant.id,
                            CatalogItem.id.in_(requested_ids),
                        )
                        .order_by(CatalogItem.id.asc())
                        .with_for_update(read=True)
                    )
                ).scalars().all()
                catalog_by_id = {row.id: row for row in catalog_rows}

                qty_by_id = {item.itemId: item.quantity for item in validated.items}
                lines: list[dict[str, Any]] = []
                total_vnd = 0
                for iid in requested_ids:
                    cat = catalog_by_id.get(iid)
                    if cat is None or cat.status != "ACTIVE":
                        raise TrustPayError(
                            status_code=422,
                            code="BUSINESS_VALIDATION_FAILED",
                            message="Mục vé không tồn tại hoặc không thuộc rạp đã chọn.",
                        )
                    qty = qty_by_id[iid]
                    unit_price = int(cat.unit_price_vnd)
                    line_total = unit_price * qty
                    total_vnd += line_total
                    lines.append({
                        "itemId": str(iid),
                        "displayName": cat.display_name,
                        "quantity": qty,
                        "unitPriceVnd": unit_price,
                        "lineTotalVnd": line_total,
                    })

                if total_vnd < 1 or total_vnd > MAX_TRANSFER_VND:
                    raise TrustPayError(
                        status_code=422,
                        code="OVER_LIMIT",
                        message="Tổng tiền giỏ vé vượt quá hạn mức 5.000.000 đ mỗi lệnh.",
                    )

                existing_rows = (
                    await db.execute(
                        select(CartItem).where(
                            CartItem.session_id == context.session_id,
                            CartItem.cart_id == cart.id,
                        )
                    )
                ).scalars().all()
                existing_by_id = {ci.catalog_item_id: ci for ci in existing_rows}

                changed = set(existing_by_id.keys()) != set(requested_ids)
                if not changed:
                    for iid in requested_ids:
                        ci = existing_by_id[iid]
                        cat = catalog_by_id[iid]
                        if (
                            int(ci.quantity) != qty_by_id[iid]
                            or int(ci.quoted_unit_price_vnd) != int(cat.unit_price_vnd)
                            or int(ci.catalog_version) != int(cat.version)
                        ):
                            changed = True
                            break

                if changed or int(cart.total_vnd) != total_vnd:
                    for iid, ci in existing_by_id.items():
                        if iid not in qty_by_id:
                            await db.delete(ci)
                    for iid in requested_ids:
                        cat = catalog_by_id[iid]
                        if iid in existing_by_id:
                            ci = existing_by_id[iid]
                            ci.quantity = qty_by_id[iid]
                            ci.quoted_unit_price_vnd = int(cat.unit_price_vnd)
                            ci.catalog_version = int(cat.version)
                        else:
                            db.add(
                                CartItem(
                                    session_id=context.session_id,
                                    cart_id=cart.id,
                                    catalog_item_id=iid,
                                    quantity=qty_by_id[iid],
                                    quoted_unit_price_vnd=int(cat.unit_price_vnd),
                                    catalog_version=int(cat.version),
                                )
                            )
                    cart.version += 1
                    cart.total_vnd = total_vnd
                    cart.updated_at = now
                    await db.flush()

                result: dict[str, object] = {
                    "cartId": str(cart.id),
                    "cartVersion": int(cart.version),
                    "merchantId": str(merchant.id),
                    "verified": True,
                    "items": lines,
                    "totalVnd": total_vnd,
                }
        return result

    async def propose_draft(
        self,
        context: AuthenticatedContext,
        *,
        operation: Literal["TRANSFER", "PAY_BILL", "CINEMA_CHECKOUT"],
        payload: dict[str, object],
    ) -> dict[str, object]:
        self._consume_tool_budget()
        raw_note = payload.get("note", "")
        note_str = raw_note if isinstance(raw_note, str) else ""

        if operation == "TRANSFER":
            parsed_cid = _parse_uuid_arg(payload.get("contactId"), "Mã người nhận không hợp lệ.")
            raw_amount = payload.get("amountVnd")
            if type(raw_amount) is not int:
                raise TrustPayError(
                    status_code=422,
                    code="BUSINESS_VALIDATION_FAILED",
                    message="Số tiền không hợp lệ.",
                )
            if raw_amount < 1:
                raise TrustPayError(
                    status_code=422,
                    code="BUSINESS_VALIDATION_FAILED",
                    message="Số tiền giao dịch phải là số nguyên dương VND.",
                )
            if raw_amount > MAX_TRANSFER_VND:
                raise TrustPayError(
                    status_code=422,
                    code="OVER_LIMIT",
                    message="Số tiền vượt quá hạn mức 5.000.000 đ mỗi lệnh.",
                )
            validated_t = _ProposeTransferPayload(
                contactId=parsed_cid,
                amountVnd=raw_amount,
                note=note_str,
            )
            async with self._session_factory() as db:
                async with db.begin():
                    draft = await create_transfer_draft(
                        db,
                        session_id=context.session_id,
                        correlation_id=context.correlation_id,
                        contact_id=validated_t.contactId,
                        amount_vnd=validated_t.amountVnd,
                        note=validated_t.note,
                    )

        elif operation == "PAY_BILL":
            parsed_bid = _parse_uuid_arg(payload.get("billId"), "Mã hóa đơn không hợp lệ.")
            validated_b = _ProposePayBillPayload(billId=parsed_bid, note=note_str)
            async with self._session_factory() as db:
                async with db.begin():
                    draft = await create_bill_draft(
                        db,
                        session_id=context.session_id,
                        correlation_id=context.correlation_id,
                        bill_id=validated_b.billId,
                        note=validated_b.note,
                    )

        elif operation == "CINEMA_CHECKOUT":
            parsed_cart_id = _parse_uuid_arg(payload.get("cartId"), "Mã giỏ vé không hợp lệ.")
            raw_ver = payload.get("cartVersion")
            if type(raw_ver) is not int or raw_ver < 1:
                raise TrustPayError(
                    status_code=422,
                    code="BUSINESS_VALIDATION_FAILED",
                    message="Phiên bản giỏ vé không hợp lệ.",
                )
            validated_c = _ProposeCinemaPayload(
                cartId=parsed_cart_id,
                cartVersion=raw_ver,
                note=note_str,
            )
            async with self._session_factory() as db:
                async with db.begin():
                    draft = await create_cinema_draft(
                        db,
                        session_id=context.session_id,
                        correlation_id=context.correlation_id,
                        cart_id=validated_c.cartId,
                        cart_version=validated_c.cartVersion,
                        note=validated_c.note,
                    )
        else:
            raise TrustPayError(
                status_code=422,
                code="POLICY_DENIED",
                message="Nghiệp vụ không được hỗ trợ trong cổng công cụ.",
            )

        return {
            "draftId": draft["draftId"],
            "version": draft["version"],
            "operation": draft["operation"],
            "totalVnd": draft["totalVnd"],
            "expiresAt": draft["expiresAt"],
        }

    async def get_transaction_status(
        self, context: AuthenticatedContext, *, transaction_id: UUID | None = None
    ) -> dict[str, object] | None:
        self._consume_tool_budget()
        async with self._session_factory() as db:
            await self._assert_active_session(db, context.session_id)
            stmt = (
                select(Transaction, Receipt)
                .join(
                    Receipt,
                    (Receipt.session_id == Transaction.session_id)
                    & (Receipt.transaction_id == Transaction.id),
                )
                .where(Transaction.session_id == context.session_id)
            )
            if transaction_id is not None:
                stmt = stmt.where(Transaction.id == transaction_id)
            else:
                stmt = stmt.order_by(
                    Transaction.committed_at.desc(), Transaction.id.desc()
                ).limit(1)
            row = (await db.execute(stmt)).first()
            if row is None:
                await db.rollback()
                return None
            tx, receipt = row
            recipient = receipt.display_data.get("recipient", {})
            result: dict[str, object] = {
                "transactionId": str(tx.id),
                "operation": tx.operation,
                "status": "SUCCEEDED",
                "recipientDisplayName": str(recipient.get("displayName", "Người nhận")),
                "totalVnd": int(tx.total_vnd),
                "committedAt": format_utc_datetime(tx.committed_at),
            }
            await db.rollback()
        return result
