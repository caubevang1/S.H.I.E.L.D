from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request
from pydantic import StringConstraints, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import SafeErrorDetail, TrustPayError
from app.core.schemas import StrictModel
from app.core.strict_json import loads_strict_json
from app.modules.identity.dependencies import get_db_session, require_session
from app.modules.identity.security import AuthenticatedSession
from app.modules.registry.service import create_contact, delete_contact, list_contacts

router = APIRouter(tags=["Contacts"])


class CreateContactRequestDto(StrictModel):
    displayName: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)
    ]
    recipientEmail: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=120)]
        | None
    ) = None
    accountLabel: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
        | None
    ) = None


@router.get("/contacts")
async def read_contacts(
    request: Request,
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    query_items = request.query_params.multi_items()
    seen_q = False
    query_value: str | None = None
    for key, val in query_items:
        if key != "q":
            raise TrustPayError(
                status_code=400,
                code="INVALID_REQUEST",
                message="Tham số truy vấn không được phép.",
                details=[SafeErrorDetail(field=key[:64], issue="UNKNOWN_QUERY_PARAM")],
            )
        if seen_q:
            raise TrustPayError(
                status_code=400,
                code="INVALID_REQUEST",
                message="Không được lặp tham số q.",
                details=[SafeErrorDetail(field="q", issue="DUPLICATE_QUERY_PARAM")],
            )
        seen_q = True
        trimmed = val.strip()
        if not (1 <= len(trimmed) <= 80):
            raise TrustPayError(
                status_code=400,
                code="INVALID_REQUEST",
                message="Từ khóa tìm kiếm phải từ 1 đến 80 ký tự.",
                details=[SafeErrorDetail(field="q", issue="INVALID_LENGTH")],
            )
        query_value = trimmed

    items = await list_contacts(
        db,
        session_id=current_session.session_id,
        query=query_value,
    )
    return {
        "data": {
            "items": [
                {
                    "contactId": str(item.contact_id),
                    "displayName": item.display_name,
                    "maskedAccount": item.masked_account,
                    "isTrustPayUser": item.is_trustpay_user,
                }
                for item in items
            ]
        },
        "meta": {"requestId": request.state.request_id},
    }


@router.post("/contacts", status_code=201)
async def add_contact(
    request: Request,
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    raw_payload = loads_strict_json(await request.body())
    try:
        dto = CreateContactRequestDto.model_validate(raw_payload)
    except ValidationError as exc:
        raise TrustPayError(
            status_code=400,
            code="INVALID_REQUEST",
            message="Thông tin người nhận chưa hợp lệ.",
            details=[
                SafeErrorDetail(
                    field=".".join(str(p) for p in err.get("loc", ("body",))[-2:])[:120],
                    issue=str(err.get("type", "INVALID_VALUE"))[:120],
                )
                for err in exc.errors()[:5]
            ],
        ) from None

    item = await create_contact(
        db,
        session_id=current_session.session_id,
        current_user_id=current_session.user_id,
        display_name=dto.displayName,
        recipient_email=dto.recipientEmail,
        account_label=dto.accountLabel,
    )
    return {
        "data": {
            "contactId": str(item.contact_id),
            "displayName": item.display_name,
            "maskedAccount": item.masked_account,
            "isTrustPayUser": item.is_trustpay_user,
        },
        "meta": {"requestId": request.state.request_id},
    }


@router.delete("/contacts/{contact_id}", status_code=200)
async def remove_contact(
    request: Request,
    contact_id: Annotated[UUID, Path()],
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    await delete_contact(
        db,
        session_id=current_session.session_id,
        contact_id=contact_id,
    )
    return {
        "data": {"deleted": True, "contactId": str(contact_id)},
        "meta": {"requestId": request.state.request_id},
    }
