"""Tiered Autonomy: standing mandates for electricity bill auto-pay (API Contracts §5.8).

There is intentionally no "execute" route: execution only happens inside a conversation turn
that produced a PAY_BILL draft covered by an ACTIVE standing mandate.
"""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request, Response
from fastapi.responses import JSONResponse
from pydantic import Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import SafeErrorDetail, ShieldError
from app.core.schemas import StrictModel
from app.core.strict_json import loads_strict_json
from app.modules.identity.dependencies import get_db_session, require_session
from app.modules.identity.security import AuthenticatedSession
from app.modules.shared.constants import AUTOPAY_MAX_AMOUNT_VND
from app.modules.transaction.autopay_service import (
    create_standing_mandate,
    list_standing_mandates,
    revoke_standing_mandate,
)

router = APIRouter(prefix="/autopay-mandates", tags=["AutopayMandates"])

UuidPattern = Annotated[
    str,
    Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"),
]


class CreateAutopayMandateDto(StrictModel):
    merchantId: UuidPattern
    billType: Literal["ELECTRICITY"]
    maxAmountVnd: Annotated[int, Field(ge=1, le=AUTOPAY_MAX_AMOUNT_VND)]
    demoPin: Annotated[str, Field(pattern=r"^[0-9]{6}$")]


@router.get("", status_code=200)
async def list_autopay_mandates_endpoint(
    request: Request,
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    items = await list_standing_mandates(db, session_id=current_session.session_id)
    await db.rollback()
    return {"data": {"items": items}, "meta": {"requestId": request.state.request_id}}


@router.post("")
async def create_autopay_mandate_endpoint(
    request: Request,
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
) -> Response:
    parsed_json = loads_strict_json(await request.body())
    try:
        dto = CreateAutopayMandateDto.model_validate(parsed_json)
    except ValidationError as exc:
        raise ShieldError(
            status_code=400,
            code="INVALID_REQUEST",
            message="Dữ liệu ủy quyền tự trả hóa đơn không hợp lệ.",
            details=[
                SafeErrorDetail(
                    field=".".join(str(p) for p in err.get("loc", ("body",))[-2:])[:120],
                    issue=str(err.get("type", "INVALID_VALUE"))[:120],
                )
                for err in exc.errors()[:5]
            ],
        ) from None

    settings: Settings = request.app.state.settings
    status_code, data = await create_standing_mandate(
        request.app.state.session_factory,
        settings=settings,
        current_session=current_session,
        raw_idempotency_key=request.headers.get("idempotency-key"),
        merchant_id=UUID(dto.merchantId),
        bill_type=dto.billType,
        max_amount_vnd=dto.maxAmountVnd,
        demo_pin=dto.demoPin,
    )
    return JSONResponse(
        status_code=status_code,
        content={"data": data, "meta": {"requestId": request.state.request_id}},
    )


@router.post("/{standing_mandate_id}/revoke", status_code=200)
async def revoke_autopay_mandate_endpoint(
    request: Request,
    standing_mandate_id: Annotated[UUID, Path()],
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
) -> dict[str, object]:
    data = await revoke_standing_mandate(
        request.app.state.session_factory,
        current_session=current_session,
        standing_mandate_id=standing_mandate_id,
    )
    return {"data": data, "meta": {"requestId": request.state.request_id}}
