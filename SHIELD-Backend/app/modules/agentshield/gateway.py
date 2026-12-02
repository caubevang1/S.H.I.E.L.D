from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import clock
from app.core.errors import ShieldError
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
from app.modules.transaction.models import Receipt, StandingMandate, Transaction
from app.modules.wallet.models import Wallet
from app.modules.wallet.service import get_user_wallet

_UUID_STR_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _coerce_strict_uuid(value: object) -> UUID:
    if isinstance(value, UUID):
        return value
    if isinstance(value, str) and _UUID_STR_RE.fullmatch(value):
        return UUID(value)
    raise ValueError("Invalid canonical UUID")


StrictUUID = Annotated[UUID, BeforeValidator(_coerce_strict_uuid)]


class _StrictToolArgs(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class _FindContactsArgs(_StrictToolArgs):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class _FindBillsArgs(_StrictToolArgs):
    bill_type: Literal["ELECTRICITY"]
    period_key: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)
    ]


class _ListMerchantsArgs(_StrictToolArgs):
    category: Literal["CINEMA", "UTILITY"]


class _GetCatalogArgs(_StrictToolArgs):
    merchant_id: StrictUUID


class _GetTransactionStatusArgs(_StrictToolArgs):
    transaction_id: StrictUUID | None = None


class _QuoteCartItemArgs(_StrictToolArgs):
    itemId: StrictUUID
    quantity: Annotated[int, Field(ge=1, le=10)]


class _QuoteCartArgs(_StrictToolArgs):
    merchantId: StrictUUID
    items: Annotated[list[_QuoteCartItemArgs], Field(min_length=1, max_length=10)]

    @model_validator(mode="after")
    def _validate_unique_items(self) -> Self:
        seen: set[UUID] = set()
        for entry in self.items:
            if entry.itemId in seen:
                raise ValueError("Duplicate itemId in cart")
            seen.add(entry.itemId)
        return self


class _ProposeTransferPayload(_StrictToolArgs):
    contactId: StrictUUID
    amountVnd: Annotated[int, Field(ge=1)]
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=140)] = ""


class _ProposePayBillPayload(_StrictToolArgs):
    billId: StrictUUID
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=140)] = ""


class _ProposeCinemaPayload(_StrictToolArgs):
    cartId: StrictUUID
    cartVersion: Annotated[int, Field(ge=1, le=2_147_483_647)]
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=140)] = ""


def _validate_strict_model(model_cls: type[BaseModel], raw: object, message: str) -> Any:
    if not isinstance(raw, dict):
        raise ShieldError(
            status_code=422,
            code="BUSINESS_VALIDATION_FAILED",
            message=message,
        )
    try:
        return model_cls.model_validate(raw)
    except ValidationError:
        raise ShieldError(
            status_code=422,
            code="BUSINESS_VALIDATION_FAILED",
            message=message,
        ) from None


class ToolGateway:
    """Closed 8-tool gateway enforcing session scope, strict args, and zero financial writes."""

    MAX_TOOL_CALLS_PER_TURN = 5

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._tool_calls_used = 0

    def _consume_tool_budget(self) -> None:
        if self._tool_calls_used >= self.MAX_TOOL_CALLS_PER_TURN:
            raise ShieldError(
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
            raise ShieldError(
                status_code=401,
                code="AUTH_REQUIRED",
                message="Phiên demo không hợp lệ hoặc đã hết hạn.",
            )
        return now

    async def find_contacts(
        self, context: AuthenticatedContext, *, query: str
    ) -> list[dict[str, str]]:
        self._consume_tool_budget()
        validated: _FindContactsArgs = _validate_strict_model(
            _FindContactsArgs,
            {"query": query},
            "Từ khóa tìm danh bạ không hợp lệ.",
        )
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
        validated: _FindBillsArgs = _validate_strict_model(
            _FindBillsArgs,
            {"bill_type": bill_type, "period_key": period_key},
            "Tham số tìm hóa đơn không hợp lệ.",
        )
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
        validated: _ListMerchantsArgs = _validate_strict_model(
            _ListMerchantsArgs,
            {"category": category},
            "Loại đối tác không hợp lệ.",
        )
        async with self._session_factory() as db:
            await self._assert_active_session(db, context.session_id)
            rows = (
                await db.execute(
                    select(Merchant)
                    .where(
                        Merchant.session_id == context.session_id,
                        Merchant.category == validated.category,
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
        validated: _GetCatalogArgs = _validate_strict_model(
            _GetCatalogArgs,
            {"merchant_id": merchant_id},
            "Mã đối tác không hợp lệ.",
        )
        async with self._session_factory() as db:
            await self._assert_active_session(db, context.session_id)
            merchant = (
                await db.execute(
                    select(Merchant).where(
                        Merchant.session_id == context.session_id,
                        Merchant.id == validated.merchant_id,
                        Merchant.status == "ACTIVE",
                    )
                )
            ).scalar_one_or_none()
            if merchant is None:
                await db.rollback()
                raise ShieldError(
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
        validated: _QuoteCartArgs = _validate_strict_model(
            _QuoteCartArgs,
            {"merchantId": merchant_id, "items": items},
            "Dữ liệu giỏ vé đầu vào không hợp lệ theo quy tắc strict.",
        )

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
                    raise ShieldError(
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
                    raise ShieldError(
                        status_code=404,
                        code="RESOURCE_NOT_FOUND",
                        message="Không tìm thấy đối tác rạp phim.",
                    )
                if merchant.status != "ACTIVE" or not merchant.verified:
                    raise ShieldError(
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
                    raise ShieldError(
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
                        raise ShieldError(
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
                    raise ShieldError(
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

        if operation == "TRANSFER":
            validated_t: _ProposeTransferPayload = _validate_strict_model(
                _ProposeTransferPayload,
                payload,
                "Payload chuyển tiền không hợp lệ theo quy tắc strict.",
            )
            if validated_t.amountVnd > MAX_TRANSFER_VND:
                raise ShieldError(
                    status_code=422,
                    code="OVER_LIMIT",
                    message="Số tiền vượt quá hạn mức 5.000.000 đ mỗi lệnh.",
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
            validated_b: _ProposePayBillPayload = _validate_strict_model(
                _ProposePayBillPayload,
                payload,
                "Payload thanh toán hóa đơn không hợp lệ theo quy tắc strict.",
            )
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
            validated_c: _ProposeCinemaPayload = _validate_strict_model(
                _ProposeCinemaPayload,
                payload,
                "Payload đặt vé xem phim không hợp lệ theo quy tắc strict.",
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
            raise ShieldError(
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
        validated: _GetTransactionStatusArgs = _validate_strict_model(
            _GetTransactionStatusArgs,
            {"transaction_id": transaction_id},
            "Mã giao dịch tra cứu không hợp lệ.",
        )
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
            if validated.transaction_id is not None:
                stmt = stmt.where(Transaction.id == validated.transaction_id)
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

    async def get_spending_summary(
        self, context: AuthenticatedContext
    ) -> dict[str, object]:
        self._consume_tool_budget()
        async with self._session_factory() as db:
            now = await self._assert_active_session(db, context.session_id)
            wallet_row = (
                await db.execute(
                    select(Wallet).where(
                        Wallet.session_id == context.session_id,
                        Wallet.kind == "USER",
                        Wallet.status == "ACTIVE",
                    )
                )
            ).scalar_one_or_none()
            if wallet_row is None:
                await db.rollback()
                raise ShieldError(
                    status_code=503,
                    code="API_UNAVAILABLE",
                    message="Không thể đọc dữ liệu ví của phiên hiện tại.",
                )

            current_period = now.strftime("%Y-%m")
            prev_year = now.year - 1 if now.month == 1 else now.year
            prev_month = 12 if now.month == 1 else now.month - 1
            prev_period = f"{prev_year:04d}-{prev_month:02d}"

            bill_rows = (
                await db.execute(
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
            ).all()

            current_bill_dto: dict[str, object] | None = None
            previous_bill_dto: dict[str, object] | None = None
            for bill, merchant in bill_rows:
                dto: dict[str, object] = {
                    "billId": str(bill.id),
                    "merchantId": str(merchant.id),
                    "merchantName": merchant.display_name,
                    "periodKey": bill.period_key,
                    "amountVnd": int(bill.amount_vnd),
                    "status": bill.status,
                    "version": int(bill.version),
                }
                if bill.period_key == current_period and current_bill_dto is None:
                    current_bill_dto = dto
                elif bill.period_key == prev_period and previous_bill_dto is None:
                    previous_bill_dto = dto
            if current_bill_dto is None and bill_rows:
                b0, m0 = bill_rows[0]
                current_bill_dto = {
                    "billId": str(b0.id),
                    "merchantId": str(m0.id),
                    "merchantName": m0.display_name,
                    "periodKey": b0.period_key,
                    "amountVnd": int(b0.amount_vnd),
                    "status": b0.status,
                    "version": int(b0.version),
                }

            bill_comparison: dict[str, object] | None = None
            if current_bill_dto is not None:
                cur_amt = int(str(current_bill_dto["amountVnd"]))
                prev_amt = (
                    int(str(previous_bill_dto["amountVnd"]))
                    if previous_bill_dto is not None
                    else 0
                )
                delta_vnd = cur_amt - prev_amt if prev_amt > 0 else 0
                delta_tenths = (
                    int(round((delta_vnd * 1000) / prev_amt)) if prev_amt > 0 else 0
                )
                sign = "+" if delta_tenths > 0 else ("-" if delta_tenths < 0 else "")
                abs_tenths = abs(delta_tenths)
                pct_str = f"{sign}{abs_tenths // 10},{abs_tenths % 10}%"
                bill_comparison = {
                    "currentPeriodKey": str(current_bill_dto["periodKey"]),
                    "currentAmountVnd": cur_amt,
                    "currentStatus": str(current_bill_dto["status"]),
                    "previousPeriodKey": (
                        str(previous_bill_dto["periodKey"])
                        if previous_bill_dto is not None
                        else None
                    ),
                    "previousAmountVnd": prev_amt if previous_bill_dto is not None else None,
                    "deltaVnd": delta_vnd,
                    "deltaPercentTenths": delta_tenths,
                    "deltaPercentDisplay": pct_str,
                }

            tx_rows = (
                await db.execute(
                    select(Transaction, Receipt)
                    .join(
                        Receipt,
                        (Receipt.session_id == Transaction.session_id)
                        & (Receipt.transaction_id == Transaction.id),
                    )
                    .where(Transaction.session_id == context.session_id)
                    .order_by(Transaction.committed_at.desc(), Transaction.id.desc())
                )
            ).all()

            paid_session_vnd = 0
            recent_transactions: list[dict[str, object]] = []
            for tx, receipt in tx_rows:
                total = int(tx.total_vnd)
                paid_session_vnd += total
                recipient = receipt.display_data.get("recipient", {})
                recent_transactions.append({
                    "transactionId": str(tx.id),
                    "operation": tx.operation,
                    "recipientDisplayName": str(recipient.get("displayName", "Người nhận")),
                    "totalVnd": total,
                    "committedAt": format_utc_datetime(tx.committed_at),
                    "billId": str(tx.bill_id) if tx.bill_id is not None else None,
                    "cartId": str(tx.cart_id) if tx.cart_id is not None else None,
                })

            contact_names = (
                await db.execute(
                    select(Contact.normalized_name).where(
                        Contact.session_id == context.session_id,
                        Contact.status == "ACTIVE",
                    )
                )
            ).scalars().all()
            name_counts: dict[str, int] = {}
            for cname in contact_names:
                name_counts[cname] = name_counts.get(cname, 0) + 1
            duplicate_names = sorted(k for k, cnt in name_counts.items() if cnt > 1)

            summary: dict[str, object] = {
                "walletId": str(wallet_row.id),
                "balanceVnd": int(wallet_row.balance_vnd),
                "openingBalanceVnd": int(wallet_row.opening_balance_vnd),
                "currency": "VND",
                "paidSessionVnd": paid_session_vnd,
                "currentBill": current_bill_dto,
                "previousBill": previous_bill_dto,
                "billComparison": bill_comparison,
                "recentTransactions": recent_transactions,
                "duplicateContactNames": duplicate_names,
            }
            await db.rollback()
        return summary

    async def list_autopay_mandates(
        self, context: AuthenticatedContext
    ) -> list[dict[str, object]]:
        """Read-only view of the session's standing mandates (no MAC/nonce/key material)."""
        self._consume_tool_budget()
        async with self._session_factory() as db:
            now = await self._assert_active_session(db, context.session_id)
            rows = (
                await db.execute(
                    select(StandingMandate, Merchant.display_name)
                    .join(
                        Merchant,
                        (Merchant.session_id == StandingMandate.session_id)
                        & (Merchant.id == StandingMandate.merchant_id),
                    )
                    .where(StandingMandate.session_id == context.session_id)
                    .order_by(StandingMandate.created_at.desc(), StandingMandate.id.desc())
                    .limit(5)
                )
            ).all()
            result: list[dict[str, object]] = []
            for sm, merchant_name in rows:
                status = sm.status
                if status == "ACTIVE" and sm.expires_at <= now:
                    status = "EXPIRED"
                result.append({
                    "standingMandateId": str(sm.id),
                    "merchantName": merchant_name,
                    "billType": sm.bill_type,
                    "maxAmountVnd": int(sm.max_amount_vnd),
                    "status": status,
                    "expiresAt": format_utc_datetime(sm.expires_at),
                })
            await db.rollback()
        return result
