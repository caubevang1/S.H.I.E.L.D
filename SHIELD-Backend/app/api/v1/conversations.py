from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request
from pydantic import Field, StringConstraints, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import SafeErrorDetail, ShieldError
from app.core.schemas import StrictModel
from app.core.strict_json import loads_strict_json
from app.modules.agent.ports import LLMProviderPort
from app.modules.agent.providers.mock import MockLLMAdapter
from app.modules.conversation.service import create_conversation, post_conversation_message
from app.modules.identity.dependencies import get_db_session, require_session
from app.modules.identity.security import AuthenticatedSession

router = APIRouter(prefix="/conversations", tags=["Conversation"])


class TurnRequestDto(StrictModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    selectedContactId: Annotated[
        str,
        Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"),
    ] | None = None


def _get_llm_adapter(request: Request) -> LLMProviderPort:
    adapter = getattr(request.app.state, "llm_adapter", None)
    if adapter is not None:
        return adapter  # type: ignore[no-any-return]
    return MockLLMAdapter()


@router.post("", status_code=201)
async def create_conversation_endpoint(
    request: Request,
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    data = await create_conversation(db, session_id=current_session.session_id)
    return {
        "data": data,
        "meta": {"requestId": request.state.request_id},
    }


@router.post("/{conversation_id}/messages", status_code=200)
async def post_message_endpoint(
    request: Request,
    conversation_id: Annotated[UUID, Path()],
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
) -> dict[str, object]:
    raw_body = await request.body()
    parsed_json = loads_strict_json(raw_body)
    try:
        dto = TurnRequestDto.model_validate(parsed_json)
    except ValidationError as exc:
        raise ShieldError(
            status_code=400,
            code="INVALID_REQUEST",
            message="Nội dung lượt hội thoại không hợp lệ.",
            details=[
                SafeErrorDetail(
                    field=".".join(str(p) for p in err.get("loc", ("body",))[-2:])[:120],
                    issue=str(err.get("type", "INVALID_VALUE"))[:120],
                )
                for err in exc.errors()[:5]
            ],
        ) from None

    selected_cid = UUID(dto.selectedContactId) if dto.selectedContactId is not None else None
    llm = _get_llm_adapter(request)
    data = await post_conversation_message(
        request.app.state.session_factory,
        session_id=current_session.session_id,
        subject_id=current_session.subject_id,
        registered_account=current_session.user_id is not None,
        conversation_id=conversation_id,
        text_input=dto.text,
        selected_contact_id=selected_cid,
        llm=llm,
        settings=request.app.state.settings,
    )
    return {
        "data": data,
        "meta": {"requestId": request.state.request_id},
    }
