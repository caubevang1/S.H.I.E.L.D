from fastapi import APIRouter, Request
from sqlalchemy import text

from app.core.config import Settings
from app.core.errors import TrustPayError

router = APIRouter()


@router.get("/healthz")
async def healthz(request: Request) -> dict[str, object]:
    """Minimal public liveness probe (no DB, no provider, no version/topology leak)."""
    return {
        "data": {"status": "OK"},
        "meta": {"requestId": request.state.request_id},
    }


@router.get("/readyz")
async def readyz(request: Request) -> dict[str, object]:
    """Internal-only readiness probe verifying DB connectivity and Alembic revision."""
    settings: Settings = request.app.state.settings
    if not settings.enable_internal_readyz:
        raise TrustPayError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="Không tìm thấy tài nguyên.",
        )
    session_factory = request.app.state.session_factory
    try:
        async with session_factory() as session:
            revision = (
                await session.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar_one_or_none()
    except Exception:
        raise TrustPayError(
            status_code=503,
            code="API_UNAVAILABLE",
            message="Cơ sở dữ liệu chưa sẵn sàng.",
        ) from None
    if revision != settings.expected_alembic_revision:
        raise TrustPayError(
            status_code=503,
            code="API_UNAVAILABLE",
            message="Schema cơ sở dữ liệu chưa khớp phiên bản yêu cầu.",
        )
    return {
        "data": {"status": "READY", "revision": revision},
        "meta": {"requestId": request.state.request_id},
    }
