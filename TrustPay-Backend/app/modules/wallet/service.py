from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import TrustPayError
from app.modules.shared.constants import CURRENCY_VND
from app.modules.wallet.models import Wallet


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
            message="Không thể đọc dữ liệu ví của phiên hiện tại.",
        )
    return WalletSummaryDto(
        wallet_id=wallet.id,
        balance_vnd=int(wallet.balance_vnd),
        currency=CURRENCY_VND,
    )
