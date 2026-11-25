from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request, Response
from fastapi.responses import JSONResponse
from pydantic import Field, StringConstraints, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import SafeErrorDetail, TrustPayError
from app.core.schemas import StrictModel
from app.core.strict_json import loads_strict_json
from app.modules.identity.dependencies import get_db_session, require_session
from app.modules.identity.security import AuthenticatedSession
from app.modules.transaction.confirm_service import confirm_draft
from app.modules.transaction.draft_service import (
    cancel_draft,
    get_draft_view,
    patch_transfer_draft,
)

router = APIRouter(prefix="/drafts", tags=["DraftAndConfirm"])

PositiveVersion = Annotated[int, Field(ge=1, le=2_147_483_647)]
UuidPattern = Annotated[
    str,
    Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"),
]


class CartItemPatchDto(StrictModel):
    itemId: UuidPattern
    quantity: Annotated[int, Field(ge=1, le=10)]


class PatchDraftRequestDto(StrictModel):
    expectedVersion: PositiveVersion
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=140)] | None = None
    contactId: UuidPattern | None = None
    amountVnd: Annotated[int, Field(ge=1, le=9_223_372_036_854_775_807)] | None = None
    cartItems: Annotated[list[CartItemPatchDto], Field(min_length=1)] | None = None


class CancelDraftRequestDto(StrictModel):
    expectedVersion: PositiveVersion


class ConfirmDraftRequestDto(StrictModel):
    expectedVersion: PositiveVersion
    demoPin: Annotated[str, Field(pattern=r"^[0-9]{6}$")]


def _validation_error(exc: ValidationError, msg: str) -> TrustPayError:
    return TrustPayError(
        status_code=400,
        code="INVALID_REQUEST",
        message=msg,
        details=[
            SafeErrorDetail(
                field=".".join(str(p) for p in err.get("loc", ("body",))[-2:])[:120],
                issue=str(err.get("type", "INVALID_VALUE"))[:120],
            )
            for err in exc.errors()[:5]
        ],
    )


@router.get("/{draft_id}", status_code=200)
async def get_draft_endpoint(
    request: Request,
    draft_id: Annotated[UUID, Path()],
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    data = await get_draft_view(
        db,
        session_id=current_session.session_id,
        draft_id=draft_id,
    )
    return {
        "data": data,
        "meta": {"requestId": request.state.request_id},
    }


@router.patch("/{draft_id}", status_code=200)
async def patch_draft_endpoint(
    request: Request,
    draft_id: Annotated[UUID, Path()],
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    raw_body = await request.body()
    parsed_json = loads_strict_json(raw_body)
    try:
        dto = PatchDraftRequestDto.model_validate(parsed_json)
    except ValidationError as exc:
        raise _validation_error(exc, "Dữ liệu chỉnh sửa bản nháp không hợp lệ.") from None

    if dto.cartItems is not None:
        raise TrustPayError(
            status_code=422,
            code="BUSINESS_VALIDATION_FAILED",
            message="Trường cartItems không áp dụng cho bản nháp chuyển tiền.",
        )

    data = await patch_transfer_draft(
        db,
        session_id=current_session.session_id,
        draft_id=draft_id,
        expected_version=dto.expectedVersion,
        amount_vnd=dto.amountVnd,
        contact_id=UUID(dto.contactId) if dto.contactId is not None else None,
        note=dto.note,
    )
    return {
        "data": data,
        "meta": {"requestId": request.state.request_id},
    }


@router.post("/{draft_id}/cancel", status_code=200)
async def cancel_draft_endpoint(
    request: Request,
    draft_id: Annotated[UUID, Path()],
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    raw_body = await request.body()
    parsed_json = loads_strict_json(raw_body)
    try:
        dto = CancelDraftRequestDto.model_validate(parsed_json)
    except ValidationError as exc:
        raise _validation_error(exc, "Dữ liệu hủy bản nháp không hợp lệ.") from None

    data = await cancel_draft(
        db,
        session_id=current_session.session_id,
        draft_id=draft_id,
        expected_version=dto.expectedVersion,
    )
    return {
        "data": data,
        "meta": {"requestId": request.state.request_id},
    }


@router.post("/{draft_id}/confirm")
async def confirm_draft_endpoint(
    request: Request,
    draft_id: Annotated[UUID, Path()],
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
) -> Response:
    raw_body = await request.body()
    parsed_json = loads_strict_json(raw_body)
    try:
        dto = ConfirmDraftRequestDto.model_validate(parsed_json)
    except ValidationError as exc:
        raise _validation_error(exc, "Dữ liệu xác nhận bản nháp không hợp lệ.") from None

    settings: Settings = request.app.state.settings
    status_code, data = await confirm_draft(
        request.app.state.session_factory,
        settings=settings,
        current_session=current_session,
        draft_id=draft_id,
        raw_idempotency_key=request.headers.get("idempotency-key"),
        expected_version=dto.expectedVersion,
        demo_pin=dto.demoPin,
    )
    return JSONResponse(
        status_code=status_code,
        content={
            "data": data,
            "meta": {"requestId": request.state.request_id},
        },
    )
