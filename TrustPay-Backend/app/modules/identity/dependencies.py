from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import TrustPayError
from app.modules.identity.security import AuthenticatedSession
from app.modules.identity.service import authenticate_cookie
from app.modules.shared.constants import COOKIE_NAME


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory = request.app.state.session_factory
    async with factory() as session:
        yield session


async def require_session(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthenticatedSession:
    raw_token = request.cookies.get(COOKIE_NAME)
    auth = await authenticate_cookie(db, raw_token)
    if auth is None:
        raise TrustPayError(
            status_code=401,
            code="AUTH_REQUIRED",
            message="Cần phiên demo hợp lệ để thực hiện thao tác này.",
        )
    return auth
