from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field, StringConstraints, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import SafeErrorDetail, TrustPayError
from app.core.schemas import StrictModel
from app.core.strict_json import loads_strict_json
from app.modules.identity.dependencies import get_db_session, require_session
from app.modules.identity.security import AuthenticatedSession
from app.modules.identity.service import (
    change_user_password,
    change_user_pin,
    format_utc_datetime,
    get_user_profile,
    login_user,
    logout_user,
    register_user,
)
from app.modules.shared.constants import COOKIE_NAME

router = APIRouter(prefix="/auth", tags=["Auth"])


class RegisterRequestDto(StrictModel):
    email: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=120)]
    displayName: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)
    ]
    password: Annotated[str, Field(min_length=8, max_length=128)]
    pin: Annotated[str, Field(pattern=r"^[0-9]{6}$")]


class LoginRequestDto(StrictModel):
    email: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=120)]
    password: Annotated[str, Field(min_length=1, max_length=128)]


class ChangePinRequestDto(StrictModel):
    currentPin: Annotated[str, Field(pattern=r"^[0-9]{6}$")]
    newPin: Annotated[str, Field(pattern=r"^[0-9]{6}$")]


class ChangePasswordRequestDto(StrictModel):
    currentPassword: Annotated[str, Field(min_length=1, max_length=128)]
    newPassword: Annotated[str, Field(min_length=8, max_length=128)]


def _client_bucket_key(request: Request) -> str:
    client = request.client
    return client.host if client else "unknown"


def _set_auth_cookie(response: Response, raw_token: str, max_age: int, secure: bool) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=raw_token,
        max_age=max_age,
        path="/",
        secure=secure,
        httponly=True,
        samesite="lax",
    )


def _clear_auth_cookie(response: Response, secure: bool) -> None:
    response.delete_cookie(
        key=COOKIE_NAME,
        path="/",
        secure=secure,
        httponly=True,
        samesite="lax",
    )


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


@router.post("/register", status_code=201)
async def register_account(
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    allowed, retry_after = request.app.state.session_rate_limiter.check_and_record(
        f"register:{_client_bucket_key(request)}"
    )
    if not allowed:
        raise TrustPayError(
            status_code=429,
            code="RATE_LIMITED",
            message="Bạn đã thao tác quá nhanh. Vui lòng thử lại sau ít phút.",
            retry_after=retry_after,
        )

    raw_payload = loads_strict_json(await request.body())
    try:
        dto = RegisterRequestDto.model_validate(raw_payload)
    except ValidationError as exc:
        raise _validation_error(exc, "Thông tin đăng ký chưa hợp lệ.") from None

    raw_token, expires_at, profile = await register_user(
        db,
        settings=settings,
        email=dto.email,
        display_name=dto.displayName,
        password=dto.password,
        pin=dto.pin,
    )
    _set_auth_cookie(
        response,
        raw_token,
        max_age=settings.auth_session_ttl_seconds,
        secure=settings.cookie_secure,
    )
    return {
        "data": {
            "user": profile,
            "expiresAt": format_utc_datetime(expires_at),
        },
        "meta": {"requestId": request.state.request_id},
    }


@router.post("/login", status_code=200)
async def login_account(
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    allowed, retry_after = request.app.state.session_rate_limiter.check_and_record(
        f"login:{_client_bucket_key(request)}"
    )
    if not allowed:
        raise TrustPayError(
            status_code=429,
            code="RATE_LIMITED",
            message="Quá số lần đăng nhập cho phép. Vui lòng thử lại sau.",
            retry_after=retry_after,
        )

    raw_payload = loads_strict_json(await request.body())
    try:
        dto = LoginRequestDto.model_validate(raw_payload)
    except ValidationError as exc:
        raise _validation_error(exc, "Thông tin đăng nhập chưa hợp lệ.") from None

    raw_token, expires_at, profile = await login_user(
        db,
        settings=settings,
        email=dto.email,
        password=dto.password,
    )
    _set_auth_cookie(
        response,
        raw_token,
        max_age=settings.auth_session_ttl_seconds,
        secure=settings.cookie_secure,
    )
    return {
        "data": {
            "user": profile,
            "expiresAt": format_utc_datetime(expires_at),
        },
        "meta": {"requestId": request.state.request_id},
    }


@router.post("/logout", status_code=200)
async def logout_account(
    request: Request,
    response: Response,
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    await logout_user(db, current_session=current_session)
    _clear_auth_cookie(response, secure=settings.cookie_secure)
    return {
        "data": {"loggedOut": True},
        "meta": {"requestId": request.state.request_id},
    }


@router.get("/me", status_code=200)
async def read_current_user(
    request: Request,
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    profile = await get_user_profile(db, current_session=current_session)
    return {
        "data": profile,
        "meta": {"requestId": request.state.request_id},
    }


@router.post("/change-pin", status_code=200)
async def update_user_pin(
    request: Request,
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    raw_payload = loads_strict_json(await request.body())
    try:
        dto = ChangePinRequestDto.model_validate(raw_payload)
    except ValidationError as exc:
        raise _validation_error(exc, "Mã PIN phải gồm đúng 6 chữ số.") from None

    await change_user_pin(
        db,
        current_session=current_session,
        current_pin=dto.currentPin,
        new_pin=dto.newPin,
    )
    return {
        "data": {"updated": True},
        "meta": {"requestId": request.state.request_id},
    }


@router.post("/change-password", status_code=200)
async def update_user_password(
    request: Request,
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    raw_payload = loads_strict_json(await request.body())
    try:
        dto = ChangePasswordRequestDto.model_validate(raw_payload)
    except ValidationError as exc:
        raise _validation_error(exc, "Mật khẩu mới phải từ 8 đến 128 ký tự.") from None

    await change_user_password(
        db,
        current_session=current_session,
        current_password=dto.currentPassword,
        new_password=dto.newPassword,
    )
    return {
        "data": {"updated": True},
        "meta": {"requestId": request.state.request_id},
    }
