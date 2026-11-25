from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import SafeErrorDetail, TrustPayError
from app.modules.audit.service import list_security_events
from app.modules.identity.dependencies import get_db_session, require_session
from app.modules.identity.security import AuthenticatedSession

router = APIRouter(prefix="/security", tags=["Security"])

VALID_DECISIONS = frozenset({"ALLOW", "BLOCK", "REVIEW"})


def _parse_utc_datetime(raw: str, field_name: str) -> datetime:
    if not raw.endswith("Z"):
        raise TrustPayError(
            status_code=400,
            code="INVALID_REQUEST",
            message="Tham số thời gian phải ở định dạng UTC ISO 8601 (Z).",
            details=[SafeErrorDetail(field=field_name, issue="INVALID_UTC_DATETIME")],
        )
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        raise TrustPayError(
            status_code=400,
            code="INVALID_REQUEST",
            message="Tham số thời gian không hợp lệ.",
            details=[SafeErrorDetail(field=field_name, issue="INVALID_UTC_DATETIME")],
        ) from None


def _validate_single_params(request: Request, allowed: frozenset[str]) -> dict[str, str]:
    seen: dict[str, str] = {}
    for key, val in request.query_params.multi_items():
        if key not in allowed:
            raise TrustPayError(
                status_code=400,
                code="INVALID_REQUEST",
                message="Tham số truy vấn không được hỗ trợ.",
                details=[SafeErrorDetail(field=key[:120], issue="UNKNOWN_QUERY_PARAM")],
            )
        if key in seen:
            raise TrustPayError(
                status_code=400,
                code="INVALID_REQUEST",
                message="Tham số truy vấn không được lặp lại.",
                details=[SafeErrorDetail(field=key[:120], issue="DUPLICATE_QUERY_PARAM")],
            )
        seen[key] = val
    return seen


@router.get("/events", status_code=200)
async def list_security_events_endpoint(
    request: Request,
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    params = _validate_single_params(
        request, frozenset({"limit", "cursor", "correlationId", "decision", "from", "to"})
    )
    limit = 20
    if "limit" in params:
        try:
            limit = int(params["limit"])
        except ValueError:
            limit = -1
        if limit < 1 or limit > 50:
            raise TrustPayError(
                status_code=400,
                code="INVALID_REQUEST",
                message="Tham số limit phải nằm trong khoảng 1..50.",
                details=[SafeErrorDetail(field="limit", issue="OUT_OF_RANGE")],
            )

    correlation_id: UUID | None = None
    if "correlationId" in params:
        try:
            correlation_id = UUID(params["correlationId"])
            if str(correlation_id) != params["correlationId"]:
                raise ValueError("non-canonical")
        except ValueError:
            raise TrustPayError(
                status_code=400,
                code="INVALID_REQUEST",
                message="Tham số correlationId phải là UUID chuẩn.",
                details=[SafeErrorDetail(field="correlationId", issue="INVALID_UUID")],
            ) from None

    decision = params.get("decision")
    if decision is not None and decision not in VALID_DECISIONS:
        raise TrustPayError(
            status_code=400,
            code="INVALID_REQUEST",
            message="Tham số decision không hợp lệ.",
            details=[SafeErrorDetail(field="decision", issue="INVALID_DECISION")],
        )

    from_dt = _parse_utc_datetime(params["from"], "from") if "from" in params else None
    to_dt = _parse_utc_datetime(params["to"], "to") if "to" in params else None
    if from_dt is not None and to_dt is not None and from_dt >= to_dt:
        raise TrustPayError(
            status_code=400,
            code="INVALID_REQUEST",
            message="Mốc thời gian from phải nhỏ hơn to.",
            details=[SafeErrorDetail(field="from", issue="INVALID_TIME_RANGE")],
        )

    settings: Settings = request.app.state.settings
    data = await list_security_events(
        db,
        signing_key=settings.mandate_hmac_key,
        session_id=current_session.session_id,
        limit=limit,
        cursor=params.get("cursor"),
        correlation_id=correlation_id,
        decision=decision,
        from_dt=from_dt,
        to_dt=to_dt,
    )
    return {
        "data": data,
        "meta": {"requestId": request.state.request_id},
    }
