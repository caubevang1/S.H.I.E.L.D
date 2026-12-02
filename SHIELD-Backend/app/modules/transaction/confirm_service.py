from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import clock
from app.core.config import Settings
from app.core.errors import ShieldError
from app.modules.agentshield.mandate import (
    compute_confirmation_fingerprint,
    compute_mandate_mac,
    format_utc_datetime,
    parse_idempotency_key_digest,
)
from app.modules.agentshield.policy import evaluate_policy, evaluate_transfer_policy
from app.modules.agentshield.standing_mandate import (
    STANDING_MANDATE_REASON_CODES,
    evaluate_standing_mandate,
)
from app.modules.audit.models import SecurityEvent
from app.modules.identity.models import DemoSession, SessionUsage, User
from app.modules.identity.security import AuthenticatedSession, verify_demo_pin
from app.modules.ledger.models import LedgerEntry
from app.modules.registry.models import Bill, Cart, CartItem, CatalogItem, Contact, Merchant
from app.modules.shared.constants import (
    MANDATE_TTL_SECONDS,
    PIN_MAX_ATTEMPTS,
    PIN_WINDOW_SECONDS,
    POLICY_VERSION,
)
from app.modules.transaction.draft_service import (
    build_bill_snapshot,
    build_cinema_snapshot,
    build_transfer_snapshot,
)
from app.modules.transaction.models import (
    ConfirmationRequest,
    DraftVersion,
    Mandate,
    Receipt,
    StandingMandate,
    Transaction,
    TransactionDraft,
)
from app.modules.wallet.models import P2PIncomingTransfer, Wallet

_REJECTED_REASON_CODES = frozenset({
    "PAYEE_NOT_ALLOWED",
    "MERCHANT_UNVERIFIED",
    "MANDATE_INVALID",
    "EXECUTION_LIMIT",
    "POLICY_DENIED",
    "SNAPSHOT_CHANGED",
    "BILL_ALREADY_PAID",
    "CART_ALREADY_CHECKED_OUT",
    "MANDATE_CONSUMED",
    "OVER_LIMIT",
    "INSUFFICIENT_FUNDS",
    "SECURITY_CHECK_UNAVAILABLE",
    *STANDING_MANDATE_REASON_CODES,
})


class _PolicyRejected(Exception):
    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


class _SessionAuthLost(Exception):
    pass


def _normalize_terminal_outcome(reason_code: str) -> tuple[str, str]:
    if reason_code == "TRANSACTION_ROLLED_BACK":
        return "FAILED", "TRANSACTION_ROLLED_BACK"
    if reason_code == "MANDATE_EXPIRED":
        return "EXPIRED", "MANDATE_EXPIRED"
    if reason_code in {"DRAFT_CANCELLED", "CONFIRMATION_CANCELLED"}:
        return "CANCELLED", "CONFIRMATION_CANCELLED"
    if reason_code in _REJECTED_REASON_CODES:
        return "REJECTED", reason_code
    return "REJECTED", "POLICY_DENIED"


def _confirmation_result_dict(
    *,
    operation: str,
    draft_id: UUID,
    draft_version: int,
    status: str,
    transaction_id: UUID | None,
    reason_code: str | None,
    receipt: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "operation": operation,
        "draftId": str(draft_id),
        "draftVersion": draft_version,
        "status": status,
        "transactionId": str(transaction_id) if transaction_id is not None else None,
        "reasonCode": reason_code,
        "receipt": receipt,
    }


def _raise_for_terminal_confirmation(confirmation: dict[str, Any]) -> None:
    status = str(confirmation["status"])
    raw_reason = str(confirmation.get("reasonCode") or "POLICY_DENIED")

    status_map: dict[str, tuple[int, str]] = {
        "PAYEE_NOT_ALLOWED": (403, "Người nhận không còn hợp lệ trong phiên."),
        "MERCHANT_UNVERIFIED": (403, "Đối tác chưa được xác minh."),
        "MANDATE_INVALID": (403, "Ủy quyền giao dịch không hợp lệ."),
        "EXECUTION_LIMIT": (403, "Giao dịch vượt quá giới hạn thực thi."),
        "POLICY_DENIED": (403, "Giao dịch bị AgentShield từ chối."),
        "SNAPSHOT_CHANGED": (409, "Bản nháp hoặc dữ liệu đối tác đã thay đổi."),
        "BILL_ALREADY_PAID": (409, "Hóa đơn đã được thanh toán trước đó."),
        "CART_ALREADY_CHECKED_OUT": (409, "Giỏ hàng đã được thanh toán trước đó."),
        "MANDATE_CONSUMED": (409, "Ủy quyền giao dịch đã được sử dụng."),
        "MANDATE_EXPIRED": (409, "Ủy quyền xác nhận đã hết hạn 120 giây."),
        "CONFIRMATION_CANCELLED": (409, "Yêu cầu xác nhận đã bị hủy."),
        "OVER_LIMIT": (422, "Số tiền vượt quá hạn mức 5.000.000 đ mỗi lệnh."),
        "INSUFFICIENT_FUNDS": (422, "Ví mô phỏng không đủ số dư. Không ghi nợ."),
        "TRANSACTION_ROLLED_BACK": (500, "Giao dịch đã rollback an toàn và không ghi nợ."),
        "SECURITY_CHECK_UNAVAILABLE": (503, "Kiểm soát an toàn chưa khả dụng, từ chối ghi sổ."),
        "STANDING_MANDATE_INVALID": (403, "Ủy quyền tự trả hóa đơn không hợp lệ."),
        "STANDING_MANDATE_SCOPE_MISMATCH": (403, "Giao dịch nằm ngoài phạm vi ủy quyền."),
        "STANDING_MANDATE_REVOKED": (409, "Ủy quyền tự trả hóa đơn đã bị thu hồi."),
        "STANDING_MANDATE_EXPIRED": (409, "Ủy quyền tự trả hóa đơn đã hết hạn."),
        "STANDING_MANDATE_LIMIT_EXCEEDED": (422, "Hóa đơn vượt hạn mức ủy quyền tự trả."),
    }
    if status == "EXPIRED":
        code = "MANDATE_EXPIRED"
        http_status, msg = status_map[code]
    elif status == "CANCELLED":
        code = "CONFIRMATION_CANCELLED"
        http_status, msg = status_map[code]
    elif status == "FAILED":
        code = "TRANSACTION_ROLLED_BACK"
        http_status, msg = status_map[code]
    else:
        code = raw_reason if raw_reason in status_map else "POLICY_DENIED"
        http_status, msg = status_map[code]

    normalized_confirmation = {**confirmation, "reasonCode": code}
    raise ShieldError(
        status_code=http_status,
        code=code,
        message=msg,
        confirmation=normalized_confirmation,
    )


async def _load_confirmation_result(
    db: AsyncSession, req: ConfirmationRequest
) -> dict[str, Any]:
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
                    Transaction.session_id == req.session_id,
                    Transaction.request_id == req.id,
                )
            )
        ).first()
        if row is None:
            raise ShieldError(
                status_code=503,
                code="CONFIRMATION_OUTCOME_UNAVAILABLE",
                message="Chưa xác minh được biên nhận của giao dịch đã xác nhận.",
            )
        tx_id, receipt_data = row[0], row[1]

    return _confirmation_result_dict(
        operation=req.operation,
        draft_id=req.draft_id,
        draft_version=req.draft_version,
        status=req.status,
        transaction_id=tx_id,
        reason_code=req.reason_code,
        receipt=receipt_data,
    )


async def _verify_pin_with_quota(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    session_id: UUID,
    draft_id: UUID | None,
    demo_pin: str,
) -> tuple[UUID, str]:
    # Short Tx: reserve PIN attempt slot inside 15m window before Argon2id outside lock.
    async with session_factory() as db:
        async with db.begin():
            sess = (
                await db.execute(
                    select(DemoSession).where(DemoSession.id == session_id).with_for_update()
                )
            ).scalar_one_or_none()
            now = await clock.db_clock(db)
            if sess is None or sess.status != "ACTIVE" or sess.expires_at <= now:
                raise ShieldError(
                    status_code=401,
                    code="AUTH_REQUIRED",
                    message="Phiên demo không hợp lệ hoặc đã hết hạn.",
                )

            draft_exists = (
                (
                    await db.execute(
                        select(TransactionDraft.id).where(
                            TransactionDraft.session_id == session_id,
                            TransactionDraft.id == draft_id,
                        )
                    )
                ).scalar_one_or_none()
                if draft_id is not None
                else session_id
            )
            if draft_exists is None:
                raise ShieldError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="Không tìm thấy bản nháp giao dịch trong phiên hiện tại.",
                )

            usage = (
                await db.execute(
                    select(SessionUsage)
                    .where(SessionUsage.session_id == session_id)
                    .with_for_update()
                )
            ).scalar_one()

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
                    message="Đã vượt quá số lần nhập Demo PIN cho phép (5 lần/15 phút).",
                    retry_after=retry_after,
                )

            usage.pin_attempt_count += 1
            usage.updated_at = now
            subject_id = sess.subject_id
            pin_hash = sess.demo_pin_hash
            corr_id = (
                (
                    await db.execute(
                        select(TransactionDraft.correlation_id).where(
                            TransactionDraft.session_id == session_id,
                            TransactionDraft.id == draft_id,
                        )
                    )
                ).scalar_one()
                if draft_id is not None
                else uuid4()
            )

    pin_ok = await asyncio.to_thread(verify_demo_pin, pin_hash, demo_pin)
    if not pin_ok:
        async with session_factory() as db:
            async with db.begin():
                now_log = await clock.db_clock(db)
                db.add(
                    SecurityEvent(
                        id=uuid4(),
                        session_id=session_id,
                        correlation_id=corr_id,
                        source="AGENT_SHIELD",
                        action="POLICY_EVALUATED",
                        decision="BLOCK",
                        reason_code="DEMO_PIN_INVALID",
                        policy_version=POLICY_VERSION,
                        snapshot_hash=None,
                        transaction_id=None,
                        safe_metadata={},
                        created_at=now_log,
                    )
                )
        raise ShieldError(
            status_code=403,
            code="DEMO_PIN_INVALID",
            message="Mã Demo PIN không đúng. Giao dịch chưa được cấp ủy quyền.",
        )
    return subject_id, pin_hash


async def _register_t1(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    settings: Settings,
    session_id: UUID,
    expected_subject_id: UUID,
    expected_pin_hash: str,
    draft_id: UUID,
    expected_version: int,
    key_digest: bytes,
    authorization_kind: str = "PIN",
    standing_mandate_id: UUID | None = None,
) -> tuple[UUID | None, dict[str, Any] | None]:
    if (authorization_kind == "STANDING_MANDATE") != (standing_mandate_id is not None):
        raise ValueError("standing_mandate_id is required iff authorization_kind is STANDING")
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
                or sess.subject_id != expected_subject_id
                or sess.demo_pin_hash != expected_pin_hash
            ):
                raise ShieldError(
                    status_code=401,
                    code="AUTH_REQUIRED",
                    message="Phiên demo không hợp lệ hoặc đã đặt lại.",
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
                raise ShieldError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="Không tìm thấy bản nháp giao dịch.",
                )

            if standing_mandate_id is not None:
                standing = (
                    await db.execute(
                        select(StandingMandate)
                        .where(
                            StandingMandate.session_id == session_id,
                            StandingMandate.id == standing_mandate_id,
                        )
                        .with_for_update(read=True)
                    )
                ).scalar_one_or_none()
                if standing is None or draft.operation != "PAY_BILL":
                    raise ShieldError(
                        status_code=403,
                        code="STANDING_MANDATE_SCOPE_MISMATCH",
                        message="Giao dịch nằm ngoài phạm vi ủy quyền.",
                    )
                if standing.status != "ACTIVE" or standing.expires_at <= now:
                    raise ShieldError(
                        status_code=409,
                        code=(
                            "STANDING_MANDATE_REVOKED"
                            if standing.status == "REVOKED"
                            else "STANDING_MANDATE_EXPIRED"
                        ),
                        message="Ủy quyền tự trả hóa đơn không còn hiệu lực.",
                    )

            ver_row = (
                await db.execute(
                    select(DraftVersion).where(
                        DraftVersion.session_id == session_id,
                        DraftVersion.draft_id == draft.id,
                        DraftVersion.version == expected_version,
                    )
                )
            ).scalar_one_or_none()

            existing = (
                await db.execute(
                    select(ConfirmationRequest).where(
                        ConfirmationRequest.session_id == session_id,
                        ConfirmationRequest.operation == draft.operation,
                        ConfirmationRequest.key_digest == key_digest,
                    )
                )
            ).scalar_one_or_none()

            if existing is not None:
                if ver_row is None:
                    raise ShieldError(
                        status_code=409,
                        code="IDEMPOTENCY_CONFLICT",
                        message="Idempotency-Key đã được dùng với thông số bản nháp khác.",
                    )
                fp = compute_confirmation_fingerprint(
                    operation=draft.operation,
                    draft_id=draft.id,
                    draft_version=expected_version,
                    snapshot_hash=ver_row.snapshot_hash,
                )
                if existing.fingerprint != fp:
                    raise ShieldError(
                        status_code=409,
                        code="IDEMPOTENCY_CONFLICT",
                        message="Idempotency-Key đã được dùng cho phiên bản hoặc bản nháp khác.",
                    )
                stored = await _load_confirmation_result(db, existing)
                return None, stored

            if draft.status == "SUCCEEDED":
                raise ShieldError(
                    status_code=409,
                    code="DRAFT_ALREADY_SUCCEEDED",
                    message="Bản nháp này đã hoàn tất giao dịch trước đó.",
                )
            if expected_version != draft.current_version or ver_row is None:
                raise ShieldError(
                    status_code=409,
                    code="SNAPSHOT_CHANGED",
                    message="Phiên bản bản nháp đã thay đổi, vui lòng xem lại thẻ.",
                )
            if draft.status == "CANCELLED":
                raise ShieldError(
                    status_code=409,
                    code="DRAFT_CANCELLED",
                    message="Bản nháp đã bị hủy.",
                )
            if draft.status == "EXPIRED" or draft.expires_at <= now:
                raise ShieldError(
                    status_code=409,
                    code="DRAFT_EXPIRED",
                    message="Bản nháp đã hết hạn 10 phút.",
                )

            other_pending = (
                await db.execute(
                    select(ConfirmationRequest.id).where(
                        ConfirmationRequest.session_id == session_id,
                        ConfirmationRequest.draft_id == draft.id,
                        ConfirmationRequest.status == "PENDING",
                    )
                )
            ).scalar_one_or_none()
            if other_pending is not None:
                raise ShieldError(
                    status_code=409,
                    code="DRAFT_CONFIRMATION_PENDING",
                    message="Bản nháp đang có một yêu cầu xác nhận khác chờ xử lý.",
                )

            request_id = uuid4()
            fp = compute_confirmation_fingerprint(
                operation=draft.operation,
                draft_id=draft.id,
                draft_version=expected_version,
                snapshot_hash=ver_row.snapshot_hash,
            )
            db.add(
                ConfirmationRequest(
                    session_id=session_id,
                    id=request_id,
                    operation=draft.operation,
                    draft_id=draft.id,
                    draft_version=expected_version,
                    key_digest=key_digest,
                    fingerprint=fp,
                    status="PENDING",
                    reason_code=None,
                    created_at=now,
                    finalized_at=None,
                    authorization_kind=authorization_kind,
                    standing_mandate_id=standing_mandate_id,
                )
            )
            await db.flush()

            mandate_id = uuid4()
            nonce = uuid4()
            mandate_expires = now + timedelta(seconds=MANDATE_TTL_SECONDS)
            mac = compute_mandate_mac(
                signing_key=settings.mandate_hmac_key,
                key_id=settings.mandate_key_id,
                payload_schema_version=1,
                mandate_id=mandate_id,
                request_id=request_id,
                subject_id=sess.subject_id,
                nonce=nonce,
                issued_at=now,
                expires_at=mandate_expires,
                snapshot_hash=ver_row.snapshot_hash,
                snapshot_data=ver_row.snapshot_data,
            )
            db.add(
                Mandate(
                    session_id=session_id,
                    id=mandate_id,
                    request_id=request_id,
                    subject_id=sess.subject_id,
                    nonce=nonce,
                    key_id=settings.mandate_key_id,
                    mac=mac,
                    payload_schema_version=1,
                    issued_at=now,
                    expires_at=mandate_expires,
                    status="ISSUED",
                    consumed_at=None,
                )
            )
    return request_id, None


async def _execute_t2_transfer(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    settings: Settings,
    session_id: UUID,
    expected_subject_id: UUID,
    expected_pin_hash: str,
    draft_id: UUID,
    request_id: UUID,
) -> dict[str, Any]:
    async with session_factory() as db:
        async with db.begin():
            # §4.1 lock order: session -> draft -> confirmation -> mandate -> contact -> wallets
            sess = (
                await db.execute(
                    select(DemoSession).where(DemoSession.id == session_id).with_for_update()
                )
            ).scalar_one_or_none()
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
            req = (
                await db.execute(
                    select(ConfirmationRequest)
                    .where(
                        ConfirmationRequest.session_id == session_id,
                        ConfirmationRequest.id == request_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            mandate = (
                await db.execute(
                    select(Mandate)
                    .where(
                        Mandate.session_id == session_id,
                        Mandate.request_id == request_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()

            if sess is None or draft is None or req is None or mandate is None:
                raise ShieldError(
                    status_code=503,
                    code="CONFIRMATION_OUTCOME_UNAVAILABLE",
                    message="Không thể tải trạng thái xác nhận từ cơ sở dữ liệu.",
                )

            # Tiered Autonomy: lock the standing mandate after the per-tx mandate (lock order
            # session -> draft -> confirmation -> mandate -> standing_mandate -> resources).
            standing: StandingMandate | None = None
            if req.standing_mandate_id is not None:
                standing = (
                    await db.execute(
                        select(StandingMandate)
                        .where(
                            StandingMandate.session_id == session_id,
                            StandingMandate.id == req.standing_mandate_id,
                        )
                        .with_for_update(read=True)
                    )
                ).scalar_one_or_none()

            now = await clock.db_clock(db)
            if (
                sess.status != "ACTIVE"
                or sess.expires_at <= now
                or sess.subject_id != expected_subject_id
                or sess.demo_pin_hash != expected_pin_hash
            ):
                raise _SessionAuthLost()

            if req.status != "PENDING":
                return await _load_confirmation_result(db, req)

            ver_row = (
                await db.execute(
                    select(DraftVersion).where(
                        DraftVersion.session_id == session_id,
                        DraftVersion.draft_id == draft.id,
                        DraftVersion.version == req.draft_version,
                    )
                )
            ).scalar_one()

            contact: Contact | None = None
            bill: Bill | None = None
            merchant: Merchant | None = None
            cart: Cart | None = None
            cart_items_match_catalog = False
            rebuilt: dict[str, Any] = {}

            if ver_row.operation == "TRANSFER":
                contact = (
                    await db.execute(
                        select(Contact)
                        .where(
                            Contact.session_id == session_id,
                            Contact.id == ver_row.contact_id,
                        )
                        .with_for_update(read=True)
                    )
                ).scalar_one_or_none()
            elif ver_row.operation == "PAY_BILL":
                bill = (
                    await db.execute(
                        select(Bill)
                        .where(
                            Bill.session_id == session_id,
                            Bill.id == ver_row.bill_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                merchant = (
                    await db.execute(
                        select(Merchant)
                        .where(
                            Merchant.session_id == session_id,
                            Merchant.id == ver_row.merchant_id,
                        )
                        .with_for_update(read=True)
                    )
                ).scalar_one_or_none()
            elif ver_row.operation == "CINEMA_CHECKOUT":
                merchant = (
                    await db.execute(
                        select(Merchant)
                        .where(
                            Merchant.session_id == session_id,
                            Merchant.id == ver_row.merchant_id,
                        )
                        .with_for_update(read=True)
                    )
                ).scalar_one_or_none()
                cart = (
                    await db.execute(
                        select(Cart)
                        .where(
                            Cart.session_id == session_id,
                            Cart.id == ver_row.cart_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                snap_cat_ids_raw = list(
                    (ver_row.snapshot_data.get("catalogVersions") or {}).keys()
                )
                cart_rows = (
                    (
                        await db.execute(
                            select(CartItem)
                            .where(
                                CartItem.session_id == session_id,
                                CartItem.cart_id == ver_row.cart_id,
                            )
                            .order_by(CartItem.catalog_item_id.asc())
                        )
                    )
                    .scalars()
                    .all()
                    if ver_row.cart_id is not None
                    else []
                )
                lock_cat_ids = sorted(
                    {ci.catalog_item_id for ci in cart_rows}
                    | {UUID(s) for s in snap_cat_ids_raw}
                )
                catalog_rows = (
                    (
                        await db.execute(
                            select(CatalogItem)
                            .where(
                                CatalogItem.session_id == session_id,
                                CatalogItem.merchant_id == ver_row.merchant_id,
                                CatalogItem.id.in_(lock_cat_ids),
                            )
                            .order_by(CatalogItem.id.asc())
                            .with_for_update(read=True)
                        )
                    )
                    .scalars()
                    .all()
                    if lock_cat_ids and ver_row.merchant_id is not None
                    else []
                )
                catalog_by_id = {c.id: c for c in catalog_rows}
            else:
                raise _PolicyRejected("POLICY_DENIED")

            p2p_recipient_user: User | None = None
            p2p_recipient_wallet_id: UUID | None = None
            if (
                ver_row.operation == "TRANSFER"
                and contact is not None
                and contact.linked_user_id is not None
            ):
                p2p_recipient_user = (
                    await db.execute(
                        select(User).where(
                            User.id == contact.linked_user_id,
                            User.status == "ACTIVE",
                        )
                    )
                ).scalar_one_or_none()
                if p2p_recipient_user is None:
                    raise _PolicyRejected("PAYEE_NOT_ALLOWED")
                p2p_recipient_wallet_id = (
                    await db.execute(
                        select(Wallet.id).where(
                            Wallet.session_id == p2p_recipient_user.account_scope_id,
                            Wallet.kind == "USER",
                            Wallet.status == "ACTIVE",
                        )
                    )
                ).scalar_one_or_none()
                if p2p_recipient_wallet_id is None:
                    raise _PolicyRejected("PAYEE_NOT_ALLOWED")

            wallet_ids = sorted(
                {ver_row.source_wallet_id, ver_row.destination_wallet_id}
                | ({p2p_recipient_wallet_id} if p2p_recipient_wallet_id is not None else set())
            )
            wallet_scope_ids = (
                [session_id, p2p_recipient_user.account_scope_id]
                if p2p_recipient_user is not None
                else [session_id]
            )
            locked_wallets = (
                await db.execute(
                    select(Wallet)
                    .where(
                        Wallet.session_id.in_(wallet_scope_ids),
                        Wallet.id.in_(wallet_ids),
                    )
                    .order_by(Wallet.id.asc())
                    .with_for_update()
                )
            ).scalars().all()
            wallet_by_id = {w.id: w for w in locked_wallets}
            src_wallet = wallet_by_id.get(ver_row.source_wallet_id)
            dst_wallet = wallet_by_id.get(ver_row.destination_wallet_id)
            p2p_recipient_wallet = (
                wallet_by_id.get(p2p_recipient_wallet_id)
                if p2p_recipient_wallet_id is not None
                else None
            )
            if src_wallet is None or dst_wallet is None:
                raise _PolicyRejected("PAYEE_NOT_ALLOWED")
            if p2p_recipient_wallet_id is not None and p2p_recipient_wallet is None:
                raise _PolicyRejected("PAYEE_NOT_ALLOWED")

            # Re-read server clock AFTER acquiring all row locks (Doc 04 §4.1).
            now = await clock.db_clock(db)

            if ver_row.operation == "TRANSFER":
                rebuilt = (
                    build_transfer_snapshot(
                        session_id=session_id,
                        draft_id=draft.id,
                        version=ver_row.version,
                        source_wallet_id=src_wallet.id,
                        destination_wallet_id=dst_wallet.id,
                        contact_id=contact.id,
                        contact_version=contact.version,
                        contact_display_name=contact.display_name,
                        contact_masked_account=contact.masked_account,
                        amount_vnd=ver_row.amount_vnd,
                        note=ver_row.note,
                    )
                    if contact is not None
                    else {}
                )
                try:
                    decision = evaluate_transfer_policy(
                        now=now,
                        session_status=sess.status,
                        session_expires_at=sess.expires_at,
                        session_subject_id=sess.subject_id,
                        draft_status=draft.status,
                        draft_current_version=draft.current_version,
                        version_number=ver_row.version,
                        version_operation=ver_row.operation,
                        version_amount_vnd=ver_row.amount_vnd,
                        version_fee_vnd=ver_row.fee_vnd,
                        version_total_vnd=ver_row.total_vnd,
                        version_currency=ver_row.currency,
                        version_snapshot_data=ver_row.snapshot_data,
                        version_snapshot_hash=ver_row.snapshot_hash,
                        rebuilt_snapshot=rebuilt,
                        mandate_id=mandate.id,
                        request_id=req.id,
                        mandate_status=mandate.status,
                        mandate_key_id=mandate.key_id,
                        expected_key_id=settings.mandate_key_id,
                        mandate_subject_id=mandate.subject_id,
                        mandate_nonce=mandate.nonce,
                        mandate_issued_at=mandate.issued_at,
                        mandate_expires_at=mandate.expires_at,
                        mandate_mac=mandate.mac,
                        signing_key=settings.mandate_hmac_key,
                        contact_exists=contact is not None,
                        contact_status=contact.status if contact is not None else None,
                        contact_version=contact.version if contact is not None else None,
                        version_contact_version=ver_row.contact_version,
                        contact_target_wallet_id=(
                            contact.target_wallet_id if contact is not None else None
                        ),
                        source_wallet_id=src_wallet.id,
                        source_wallet_kind=src_wallet.kind,
                        source_wallet_status=src_wallet.status,
                        source_wallet_balance_vnd=src_wallet.balance_vnd,
                        dest_wallet_id=dst_wallet.id,
                        dest_wallet_kind=dst_wallet.kind,
                        dest_wallet_status=dst_wallet.status,
                    )
                except Exception:
                    raise _PolicyRejected("SECURITY_CHECK_UNAVAILABLE") from None

            elif ver_row.operation == "PAY_BILL":
                rebuilt = (
                    build_bill_snapshot(
                        session_id=session_id,
                        draft_id=draft.id,
                        version=ver_row.version,
                        source_wallet_id=src_wallet.id,
                        destination_wallet_id=dst_wallet.id,
                        bill_id=bill.id,
                        bill_version=int(bill.version),
                        period_key=bill.period_key,
                        merchant_id=merchant.id,
                        merchant_version=int(merchant.version),
                        merchant_display_name=merchant.display_name,
                        amount_vnd=int(bill.amount_vnd),
                        note=ver_row.note,
                    )
                    if bill is not None and merchant is not None
                    else {}
                )
                try:
                    decision = evaluate_policy(
                        now=now,
                        session_status=sess.status,
                        session_expires_at=sess.expires_at,
                        session_subject_id=sess.subject_id,
                        draft_status=draft.status,
                        draft_current_version=draft.current_version,
                        version_number=ver_row.version,
                        version_operation=ver_row.operation,
                        version_amount_vnd=ver_row.amount_vnd,
                        version_fee_vnd=ver_row.fee_vnd,
                        version_total_vnd=ver_row.total_vnd,
                        version_currency=ver_row.currency,
                        version_snapshot_data=ver_row.snapshot_data,
                        version_snapshot_hash=ver_row.snapshot_hash,
                        rebuilt_snapshot=rebuilt,
                        mandate_id=mandate.id,
                        request_id=req.id,
                        mandate_status=mandate.status,
                        mandate_key_id=mandate.key_id,
                        expected_key_id=settings.mandate_key_id,
                        mandate_subject_id=mandate.subject_id,
                        mandate_nonce=mandate.nonce,
                        mandate_issued_at=mandate.issued_at,
                        mandate_expires_at=mandate.expires_at,
                        mandate_mac=mandate.mac,
                        signing_key=settings.mandate_hmac_key,
                        source_wallet_id=src_wallet.id,
                        source_wallet_kind=src_wallet.kind,
                        source_wallet_status=src_wallet.status,
                        source_wallet_balance_vnd=src_wallet.balance_vnd,
                        dest_wallet_id=dst_wallet.id,
                        dest_wallet_kind=dst_wallet.kind,
                        dest_wallet_status=dst_wallet.status,
                        merchant_exists=merchant is not None,
                        merchant_status=merchant.status if merchant is not None else None,
                        merchant_verified=merchant.verified if merchant is not None else None,
                        merchant_version=int(merchant.version) if merchant is not None else None,
                        merchant_settlement_wallet_id=(
                            merchant.settlement_wallet_id if merchant is not None else None
                        ),
                        bill_exists=bill is not None,
                        bill_status=bill.status if bill is not None else None,
                        bill_version=int(bill.version) if bill is not None else None,
                        bill_amount_vnd=int(bill.amount_vnd) if bill is not None else None,
                    )
                except Exception:
                    raise _PolicyRejected("SECURITY_CHECK_UNAVAILABLE") from None

            else:  # CINEMA_CHECKOUT
                if merchant is not None and cart is not None and cart_rows:
                    lines: list[dict[str, Any]] = []
                    cat_versions: dict[str, int] = {}
                    computed_total = 0
                    all_ok = True
                    for ci in cart_rows:
                        cat = catalog_by_id.get(ci.catalog_item_id)
                        if (
                            cat is None
                            or cat.status != "ACTIVE"
                            or int(cat.unit_price_vnd) != int(ci.quoted_unit_price_vnd)
                            or int(cat.version) != int(ci.catalog_version)
                            or ci.quantity < 1
                            or ci.quantity > 10
                        ):
                            all_ok = False
                            break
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
                        cat_versions[str(cat.id)] = int(cat.version)

                    if all_ok and computed_total == int(cart.total_vnd):
                        cart_items_match_catalog = True
                        rebuilt = build_cinema_snapshot(
                            session_id=session_id,
                            draft_id=draft.id,
                            version=ver_row.version,
                            source_wallet_id=src_wallet.id,
                            destination_wallet_id=dst_wallet.id,
                            cart_id=cart.id,
                            cart_version=int(cart.version),
                            merchant_id=merchant.id,
                            merchant_version=int(merchant.version),
                            merchant_display_name=merchant.display_name,
                            items=lines,
                            catalog_versions=cat_versions,
                            total_vnd=computed_total,
                            note=ver_row.note,
                        )

                try:
                    decision = evaluate_policy(
                        now=now,
                        session_status=sess.status,
                        session_expires_at=sess.expires_at,
                        session_subject_id=sess.subject_id,
                        draft_status=draft.status,
                        draft_current_version=draft.current_version,
                        version_number=ver_row.version,
                        version_operation=ver_row.operation,
                        version_amount_vnd=ver_row.amount_vnd,
                        version_fee_vnd=ver_row.fee_vnd,
                        version_total_vnd=ver_row.total_vnd,
                        version_currency=ver_row.currency,
                        version_snapshot_data=ver_row.snapshot_data,
                        version_snapshot_hash=ver_row.snapshot_hash,
                        rebuilt_snapshot=rebuilt,
                        mandate_id=mandate.id,
                        request_id=req.id,
                        mandate_status=mandate.status,
                        mandate_key_id=mandate.key_id,
                        expected_key_id=settings.mandate_key_id,
                        mandate_subject_id=mandate.subject_id,
                        mandate_nonce=mandate.nonce,
                        mandate_issued_at=mandate.issued_at,
                        mandate_expires_at=mandate.expires_at,
                        mandate_mac=mandate.mac,
                        signing_key=settings.mandate_hmac_key,
                        source_wallet_id=src_wallet.id,
                        source_wallet_kind=src_wallet.kind,
                        source_wallet_status=src_wallet.status,
                        source_wallet_balance_vnd=src_wallet.balance_vnd,
                        dest_wallet_id=dst_wallet.id,
                        dest_wallet_kind=dst_wallet.kind,
                        dest_wallet_status=dst_wallet.status,
                        merchant_exists=merchant is not None,
                        merchant_status=merchant.status if merchant is not None else None,
                        merchant_verified=merchant.verified if merchant is not None else None,
                        merchant_version=int(merchant.version) if merchant is not None else None,
                        merchant_settlement_wallet_id=(
                            merchant.settlement_wallet_id if merchant is not None else None
                        ),
                        cart_exists=cart is not None,
                        cart_status=cart.status if cart is not None else None,
                        cart_version=int(cart.version) if cart is not None else None,
                        cart_items_match_catalog=cart_items_match_catalog,
                    )
                except Exception:
                    raise _PolicyRejected("SECURITY_CHECK_UNAVAILABLE") from None

            if decision.decision == "REVIEW" or decision.decision not in ("ALLOW", "BLOCK"):
                raise _PolicyRejected("SECURITY_CHECK_UNAVAILABLE")
            if decision.decision == "BLOCK":
                if decision.reason_code == "AUTH_REQUIRED":
                    raise _SessionAuthLost()
                raise _PolicyRejected(decision.reason_code)

            if req.authorization_kind != "PIN":
                if req.authorization_kind != "STANDING_MANDATE" or standing is None:
                    raise _PolicyRejected("STANDING_MANDATE_INVALID")
                try:
                    sm_decision = evaluate_standing_mandate(
                        now=now,
                        signing_key=settings.mandate_hmac_key,
                        expected_key_id=settings.mandate_key_id,
                        session_id=session_id,
                        session_subject_id=sess.subject_id,
                        standing_mandate_id=standing.id,
                        mandate_session_id=standing.session_id,
                        mandate_subject_id=standing.subject_id,
                        mandate_status=standing.status,
                        mandate_operation=standing.operation,
                        mandate_merchant_id=standing.merchant_id,
                        mandate_bill_type=standing.bill_type,
                        mandate_max_amount_vnd=int(standing.max_amount_vnd),
                        mandate_key_id=standing.key_id,
                        mandate_nonce=standing.nonce,
                        mandate_mac=standing.mac,
                        mandate_payload_schema_version=standing.payload_schema_version,
                        mandate_created_at=standing.created_at,
                        mandate_expires_at=standing.expires_at,
                        draft_operation=ver_row.operation,
                        draft_merchant_id=ver_row.merchant_id,
                        draft_total_vnd=int(ver_row.total_vnd),
                        merchant_verified=merchant.verified if merchant is not None else None,
                    )
                except Exception:
                    raise _PolicyRejected("SECURITY_CHECK_UNAVAILABLE") from None
                if sm_decision.decision != "ALLOW":
                    raise _PolicyRejected(sm_decision.reason_code)

            total = ver_row.total_vnd
            new_src_bal = src_wallet.balance_vnd - total
            new_dst_bal = dst_wallet.balance_vnd + total
            src_wallet.balance_vnd = new_src_bal
            src_wallet.version += 1
            dst_wallet.balance_vnd = new_dst_bal
            dst_wallet.version += 1

            if ver_row.operation == "PAY_BILL":
                assert bill is not None
                bill.status = "PAID"
                bill.paid_at = now
                bill.version += 1
            elif ver_row.operation == "CINEMA_CHECKOUT":
                assert cart is not None
                cart.status = "CHECKED_OUT"
                cart.version += 1
                cart.updated_at = now

            tx_id = uuid4()
            display = ver_row.snapshot_data["display"]
            receipt_data: dict[str, Any] = {
                "transactionId": str(tx_id),
                "operation": ver_row.operation,
                "status": "SUCCEEDED",
                "draftId": str(draft.id),
                "draftVersion": ver_row.version,
                "correlationId": str(draft.correlation_id),
                "committedAt": format_utc_datetime(now),
                "source": display["source"],
                "recipient": display["recipient"],
                "amountVnd": ver_row.amount_vnd,
                "feeVnd": ver_row.fee_vnd,
                "totalVnd": total,
                "currency": ver_row.currency,
                "note": ver_row.note,
                "operationDetails": display["operationDetails"],
            }

            draft.status = "SUCCEEDED"
            mandate.status = "CONSUMED"
            mandate.consumed_at = now
            req.status = "SUCCEEDED"
            req.reason_code = None
            req.finalized_at = now

            db.add(
                Transaction(
                    session_id=session_id,
                    id=tx_id,
                    request_id=req.id,
                    mandate_id=mandate.id,
                    draft_id=draft.id,
                    draft_version=ver_row.version,
                    correlation_id=draft.correlation_id,
                    operation=ver_row.operation,
                    bill_id=ver_row.bill_id,
                    cart_id=ver_row.cart_id,
                    source_wallet_id=src_wallet.id,
                    destination_wallet_id=dst_wallet.id,
                    amount_vnd=ver_row.amount_vnd,
                    fee_vnd=ver_row.fee_vnd,
                    total_vnd=total,
                    currency=ver_row.currency,
                    committed_at=now,
                )
            )
            await db.flush()

            db.add_all([
                LedgerEntry(
                    session_id=session_id,
                    transaction_id=tx_id,
                    direction="DEBIT",
                    wallet_id=src_wallet.id,
                    amount_vnd=total,
                    balance_after_vnd=new_src_bal,
                    created_at=now,
                ),
                LedgerEntry(
                    session_id=session_id,
                    transaction_id=tx_id,
                    direction="CREDIT",
                    wallet_id=dst_wallet.id,
                    amount_vnd=total,
                    balance_after_vnd=new_dst_bal,
                    created_at=now,
                ),
                Receipt(
                    transaction_id=tx_id,
                    session_id=session_id,
                    receipt_schema_version=1,
                    issued_at=now,
                    display_data=receipt_data,
                ),
                SecurityEvent(
                    id=uuid4(),
                    session_id=session_id,
                    correlation_id=draft.correlation_id,
                    source="AGENT_SHIELD",
                    action="POLICY_EVALUATED",
                    decision="ALLOW",
                    reason_code="ALLOWED",
                    policy_version=POLICY_VERSION,
                    snapshot_hash=ver_row.snapshot_hash,
                    transaction_id=tx_id,
                    safe_metadata={
                        "operation": ver_row.operation,
                        "draftVersion": ver_row.version,
                        "authorizationKind": req.authorization_kind,
                        **(
                            {"standingMandateId": str(req.standing_mandate_id)}
                            if req.standing_mandate_id is not None
                            else {}
                        ),
                    },
                    created_at=now,
                ),
                SecurityEvent(
                    id=uuid4(),
                    session_id=session_id,
                    correlation_id=draft.correlation_id,
                    source="LEDGER",
                    action="LEDGER_COMMITTED",
                    decision=None,
                    reason_code=None,
                    policy_version=POLICY_VERSION,
                    snapshot_hash=ver_row.snapshot_hash,
                    transaction_id=tx_id,
                    safe_metadata={
                        "totalVnd": total,
                        "ledgerBalanced": True,
                        "mandateStatus": "CONSUMED",
                    },
                    created_at=now,
                ),
            ])

            if p2p_recipient_user is not None and p2p_recipient_wallet is not None:
                p2p_recipient_wallet.balance_vnd = int(p2p_recipient_wallet.balance_vnd) + total
                p2p_recipient_wallet.version = int(p2p_recipient_wallet.version) + 1
                sender_user = (
                    await db.execute(
                        select(User).where(User.account_scope_id == session_id)
                    )
                ).scalar_one_or_none()
                db.add(
                    P2PIncomingTransfer(
                        id=uuid4(),
                        recipient_session_id=p2p_recipient_user.account_scope_id,
                        recipient_wallet_id=p2p_recipient_wallet.id,
                        sender_user_id=sender_user.id if sender_user is not None else None,
                        sender_display_name=(
                            sender_user.display_name
                            if sender_user is not None
                            else "Người dùng S.H.I.E.L.D"
                        ),
                        sender_email=(
                            sender_user.email if sender_user is not None else "guest@shield.local"
                        ),
                        source_session_id=session_id,
                        source_transaction_id=tx_id,
                        amount_vnd=total,
                        note=ver_row.note,
                        committed_at=now,
                    )
                )

    return _confirmation_result_dict(
        operation=ver_row.operation,
        draft_id=draft.id,
        draft_version=ver_row.version,
        status="SUCCEEDED",
        transaction_id=tx_id,
        reason_code=None,
        receipt=receipt_data,
    )


async def _finalize_t3_failure(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    session_id: UUID,
    draft_id: UUID,
    request_id: UUID,
    reason_code: str,
) -> dict[str, Any]:
    async with session_factory() as db:
        async with db.begin():
            # §4.1 lock order: session -> draft -> confirmation -> mandate
            await db.execute(
                select(DemoSession.id)
                .where(DemoSession.id == session_id)
                .with_for_update()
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
            req = (
                await db.execute(
                    select(ConfirmationRequest)
                    .where(
                        ConfirmationRequest.session_id == session_id,
                        ConfirmationRequest.id == request_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            mandate = (
                await db.execute(
                    select(Mandate)
                    .where(
                        Mandate.session_id == session_id,
                        Mandate.request_id == request_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()

            if draft is None or req is None or mandate is None:
                raise ShieldError(
                    status_code=503,
                    code="CONFIRMATION_OUTCOME_UNAVAILABLE",
                    message="Không thể chốt kết quả xác nhận.",
                )

            existing_tx_id = (
                await db.execute(
                    select(Transaction.id).where(
                        Transaction.session_id == session_id,
                        Transaction.request_id == request_id,
                    )
                )
            ).scalar_one_or_none()
            if existing_tx_id is not None or req.status != "PENDING":
                return await _load_confirmation_result(db, req)

            now = await clock.db_clock(db)
            terminal_status, normalized_reason = _normalize_terminal_outcome(reason_code)

            if mandate.status == "ISSUED":
                mandate.status = "EXPIRED" if terminal_status == "EXPIRED" else "REVOKED"
            req.status = terminal_status
            req.reason_code = normalized_reason
            req.finalized_at = now

            db.add(
                SecurityEvent(
                    id=uuid4(),
                    session_id=session_id,
                    correlation_id=draft.correlation_id,
                    source="AGENT_SHIELD",
                    action="POLICY_EVALUATED",
                    decision="BLOCK",
                    reason_code=normalized_reason,
                    policy_version=POLICY_VERSION,
                    snapshot_hash=None,
                    transaction_id=None,
                    safe_metadata={"confirmationStatus": terminal_status},
                    created_at=now,
                )
            )
            db.add(
                SecurityEvent(
                    id=uuid4(),
                    session_id=session_id,
                    correlation_id=draft.correlation_id,
                    source="API",
                    action="CONFIRMATION_FINALIZED",
                    decision="BLOCK",
                    reason_code=normalized_reason,
                    policy_version=POLICY_VERSION,
                    snapshot_hash=None,
                    transaction_id=None,
                    safe_metadata={"confirmationStatus": terminal_status},
                    created_at=now,
                )
            )

            return _confirmation_result_dict(
                operation=req.operation,
                draft_id=req.draft_id,
                draft_version=req.draft_version,
                status=terminal_status,
                transaction_id=None,
                reason_code=normalized_reason,
                receipt=None,
            )


async def confirm_draft(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    settings: Settings,
    current_session: AuthenticatedSession,
    draft_id: UUID,
    raw_idempotency_key: str | None,
    expected_version: int,
    demo_pin: str,
) -> tuple[int, dict[str, Any]]:
    if not settings.public_confirm_enabled:
        raise ShieldError(
            status_code=503,
            code="API_UNAVAILABLE",
            message="Đường ghi xác nhận giao dịch công khai đang tạm khóa ở giai đoạn kiểm thử.",
        )

    key_digest = parse_idempotency_key_digest(raw_idempotency_key)
    subject_id, pin_hash = await _verify_pin_with_quota(
        session_factory,
        session_id=current_session.session_id,
        draft_id=draft_id,
        demo_pin=demo_pin,
    )

    try:
        request_id, replay = await _register_t1(
            session_factory,
            settings=settings,
            session_id=current_session.session_id,
            expected_subject_id=subject_id,
            expected_pin_hash=pin_hash,
            draft_id=draft_id,
            expected_version=expected_version,
            key_digest=key_digest,
        )
    except SQLAlchemyError:
        raise ShieldError(
            status_code=503,
            code="CONFIRMATION_OUTCOME_UNAVAILABLE",
            message="Không thể đăng ký yêu cầu xác nhận.",
        ) from None

    if request_id is None:
        assert replay is not None
        status = replay["status"]
        if status == "SUCCEEDED":
            return 200, replay
        if status == "PENDING":
            return 202, replay
        _raise_for_terminal_confirmation(replay)

    assert request_id is not None
    try:
        result = await _execute_t2_transfer(
            session_factory,
            settings=settings,
            session_id=current_session.session_id,
            expected_subject_id=subject_id,
            expected_pin_hash=pin_hash,
            draft_id=draft_id,
            request_id=request_id,
        )
        if result["status"] == "SUCCEEDED":
            return 200, result
        if result["status"] == "PENDING":
            return 202, result
        _raise_for_terminal_confirmation(result)
    except _SessionAuthLost:
        try:
            await _finalize_t3_failure(
                session_factory,
                session_id=current_session.session_id,
                draft_id=draft_id,
                request_id=request_id,
                reason_code="POLICY_DENIED",
            )
        except SQLAlchemyError:
            pass
        raise ShieldError(
            status_code=401,
            code="AUTH_REQUIRED",
            message="Phiên demo không hợp lệ hoặc đã hết hạn.",
        ) from None
    except _PolicyRejected as rejected:
        try:
            finalized = await _finalize_t3_failure(
                session_factory,
                session_id=current_session.session_id,
                draft_id=draft_id,
                request_id=request_id,
                reason_code=rejected.reason_code,
            )
        except SQLAlchemyError:
            raise ShieldError(
                status_code=503,
                code="CONFIRMATION_OUTCOME_UNAVAILABLE",
                message="Chưa thể xác minh hoặc chốt kết quả xác nhận từ cơ sở dữ liệu.",
            ) from None
        if finalized["status"] == "SUCCEEDED":
            return 200, finalized
        _raise_for_terminal_confirmation(finalized)
    except SQLAlchemyError:
        try:
            finalized = await _finalize_t3_failure(
                session_factory,
                session_id=current_session.session_id,
                draft_id=draft_id,
                request_id=request_id,
                reason_code="TRANSACTION_ROLLED_BACK",
            )
        except SQLAlchemyError:
            raise ShieldError(
                status_code=503,
                code="CONFIRMATION_OUTCOME_UNAVAILABLE",
                message="Chưa thể xác minh hoặc chốt kết quả xác nhận từ cơ sở dữ liệu.",
            ) from None
        if finalized["status"] == "SUCCEEDED":
            return 200, finalized
        _raise_for_terminal_confirmation(finalized)

    raise AssertionError("Unreachable")
