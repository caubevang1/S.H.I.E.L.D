from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.identity.dependencies import get_db_session, require_session
from app.modules.identity.security import AuthenticatedSession
from app.modules.wallet.service import get_user_wallet

router = APIRouter(tags=["Wallet"])


@router.get("/wallet")
async def read_wallet(
    request: Request,
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    wallet = await get_user_wallet(db, session_id=current_session.session_id)
    return {
        "data": {
            "walletId": str(wallet.wallet_id),
            "balanceVnd": wallet.balance_vnd,
            "currency": wallet.currency,
        },
        "meta": {"requestId": request.state.request_id},
    }
