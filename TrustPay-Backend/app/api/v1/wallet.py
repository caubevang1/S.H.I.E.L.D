from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import Field, StringConstraints, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import SafeErrorDetail, TrustPayError
from app.core.schemas import StrictModel
from app.core.strict_json import loads_strict_json
from app.modules.identity.dependencies import get_db_session, require_session
from app.modules.identity.security import AuthenticatedSession
from app.modules.wallet.service import (
    get_user_wallet,
    list_user_bills,
    list_wallet_activity,
    topup_user_wallet,
)

router = APIRouter(tags=["Wallet"])


class WalletTopupRequestDto(StrictModel):
    amountVnd: Annotated[int, Field(ge=10_000, le=50_000_000)]
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=140)] = ""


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


@router.post("/wallet/topup", status_code=200)
async def topup_wallet(
    request: Request,
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    raw_payload = loads_strict_json(await request.body())
    try:
        dto = WalletTopupRequestDto.model_validate(raw_payload)
    except ValidationError as exc:
        raise TrustPayError(
            status_code=400,
            code="INVALID_REQUEST",
            message="Số tiền nạp không hợp lệ (từ 10.000 đ đến 50.000.000 đ).",
            details=[
                SafeErrorDetail(
                    field=".".join(str(p) for p in err.get("loc", ("body",))[-2:])[:120],
                    issue=str(err.get("type", "INVALID_VALUE"))[:120],
                )
                for err in exc.errors()[:5]
            ],
        ) from None

    result = await topup_user_wallet(
        db,
        session_id=current_session.session_id,
        amount_vnd=dto.amountVnd,
        note=dto.note,
    )
    return {
        "data": result,
        "meta": {"requestId": request.state.request_id},
    }


@router.get("/wallet/bills", status_code=200)
async def read_wallet_bills(
    request: Request,
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    bills = await list_user_bills(db, session_id=current_session.session_id)
    return {
        "data": {"items": bills},
        "meta": {"requestId": request.state.request_id},
    }


@router.get("/wallet/activity", status_code=200)
async def read_wallet_activity(
    request: Request,
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    raw_limit = request.query_params.get("limit")
    limit = 50
    if raw_limit is not None:
        try:
            limit = int(raw_limit)
        except ValueError:
            limit = -1
        if not (1 <= limit <= 100):
            raise TrustPayError(
                status_code=400,
                code="INVALID_REQUEST",
                message="Tham số limit phải nằm trong khoảng 1..100.",
                details=[SafeErrorDetail(field="limit", issue="OUT_OF_RANGE")],
            )
    items = await list_wallet_activity(
        db,
        session_id=current_session.session_id,
        limit=limit,
    )
    return {
        "data": {"items": items},
        "meta": {"requestId": request.state.request_id},
    }
