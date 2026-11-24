from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.health import router as health_router
from app.api.v1.router import router as api_v1_router
from app.core.config import Settings, get_settings
from app.core.database import build_async_engine, build_session_factory
from app.core.errors import TrustPayError
from app.core.middleware import TrustPaySecurityMiddleware, build_error_json
from app.modules.identity.security import SlidingWindowRateLimiter


def create_app(
    settings: Settings | None = None,
    *,
    use_null_pool: bool = False,
) -> FastAPI:
    resolved_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = build_async_engine(resolved_settings, use_null_pool=use_null_pool)
        app.state.engine = engine
        app.state.session_factory = build_session_factory(engine)
        app.state.session_rate_limiter = SlidingWindowRateLimiter(
            max_requests=resolved_settings.session_rate_limit_max,
            window_seconds=resolved_settings.session_rate_limit_window_seconds,
        )
        try:
            yield
        finally:
            await engine.dispose()

    docs_url = "/docs" if resolved_settings.expose_openapi else None
    redoc_url = "/redoc" if resolved_settings.expose_openapi else None
    openapi_url = "/openapi.json" if resolved_settings.expose_openapi else None

    app = FastAPI(
        title="TrustPay AI & AgentShield API",
        version="0.1.0",
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.add_middleware(TrustPaySecurityMiddleware, settings=resolved_settings)

    @app.exception_handler(TrustPayError)
    async def handle_trustpay_error(request: Request, exc: TrustPayError) -> JSONResponse:
        request_id = getattr(request.state, "request_id", "00000000-0000-4000-8000-000000000000")
        return build_error_json(
            request_id=request_id,
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            details=[{"field": d.field, "issue": d.issue} for d in exc.details],
            retry_after=exc.retry_after,
            confirmation=exc.confirmation,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", "00000000-0000-4000-8000-000000000000")
        details = [
            {
                "field": ".".join(str(part) for part in err.get("loc", ("body",))[-2:])[:120],
                "issue": str(err.get("type", "INVALID_VALUE"))[:120],
            }
            for err in exc.errors()[:5]
        ]
        return build_error_json(
            request_id=request_id,
            status_code=400,
            code="INVALID_REQUEST",
            message="Yêu cầu không đúng định dạng.",
            details=details,
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        request_id = getattr(request.state, "request_id", "00000000-0000-4000-8000-000000000000")
        if exc.status_code == 404:
            return build_error_json(
                request_id=request_id,
                status_code=404,
                code="RESOURCE_NOT_FOUND",
                message="Không tìm thấy tài nguyên.",
            )
        return build_error_json(
            request_id=request_id,
            status_code=exc.status_code,
            code="INVALID_REQUEST",
            message="Yêu cầu không hợp lệ.",
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        request_id = getattr(request.state, "request_id", "00000000-0000-4000-8000-000000000000")
        return build_error_json(
            request_id=request_id,
            status_code=500,
            code="INTERNAL_ERROR",
            message="Hệ thống gặp lỗi nội bộ.",
        )

    app.include_router(health_router)
    app.include_router(api_v1_router)
    return app


app = create_app()
