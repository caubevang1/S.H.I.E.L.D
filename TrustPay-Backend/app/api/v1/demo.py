from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import TrustPayError
from app.modules.identity.dependencies import get_db_session, require_session
from app.modules.identity.security import AuthenticatedSession
from app.modules.identity.service import create_session, format_utc_datetime, reset_session
from app.modules.shared.constants import COOKIE_NAME, CURRENCY_VND

router = APIRouter(prefix="/demo", tags=["DemoSession"])


def _client_bucket_key(request: Request) -> str:
    client = request.client
    return client.host if client else "unknown"


def _set_session_cookie(response: Response, raw_token: str, max_age: int, secure: bool) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=raw_token,
        max_age=max_age,
        path="/",
        secure=secure,
        httponly=True,
        samesite="lax",
    )


@router.post("/sessions", status_code=201)
async def create_demo_session(
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    allowed, retry_after = request.app.state.session_rate_limiter.check_and_record(
        _client_bucket_key(request)
    )
    if not allowed:
        raise TrustPayError(
            status_code=429,
            code="RATE_LIMITED",
            message="Quá số lần tạo phiên cho phép. Vui lòng thử lại sau.",
            retry_after=retry_after,
        )

    raw_token, expires_at = await create_session(
        db,
        settings=settings,
        existing_token=request.cookies.get(COOKIE_NAME),
    )
    _set_session_cookie(
        response,
        raw_token,
        max_age=settings.session_ttl_seconds,
        secure=settings.cookie_secure,
    )
    return {
        "data": {
            "sandbox": True,
            "currency": CURRENCY_VND,
            "expiresAt": format_utc_datetime(expires_at),
            "seedProfile": settings.seed_profile,
        },
        "meta": {"requestId": request.state.request_id},
    }


@router.post("/reset", status_code=200)
async def reset_demo_session(
    request: Request,
    response: Response,
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    allowed, retry_after = request.app.state.session_rate_limiter.check_and_record(
        _client_bucket_key(request)
    )
    if not allowed:
        raise TrustPayError(
            status_code=429,
            code="RATE_LIMITED",
            message="Quá số lần đặt lại phiên cho phép. Vui lòng thử lại sau.",
            retry_after=retry_after,
        )

    raw_token, expires_at = await reset_session(
        db,
        settings=settings,
        current_session=current_session,
    )
    _set_session_cookie(
        response,
        raw_token,
        max_age=settings.session_ttl_seconds,
        secure=settings.cookie_secure,
    )
    return {
        "data": {
            "sandbox": True,
            "currency": CURRENCY_VND,
            "expiresAt": format_utc_datetime(expires_at),
            "seedProfile": settings.seed_profile,
        },
        "meta": {"requestId": request.state.request_id},
    }
