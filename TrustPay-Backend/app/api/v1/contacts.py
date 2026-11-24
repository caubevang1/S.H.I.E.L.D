from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import SafeErrorDetail, TrustPayError
from app.modules.identity.dependencies import get_db_session, require_session
from app.modules.identity.security import AuthenticatedSession
from app.modules.registry.service import list_contacts

router = APIRouter(tags=["Contacts"])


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
                }
                for item in items
            ]
        },
        "meta": {"requestId": request.state.request_id},
    }
