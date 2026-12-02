import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.health import router as health_router
from app.api.v1.router import router as api_v1_router
from app.core.config import Settings, get_settings
from app.core.database import build_async_engine, build_session_factory
from app.core.errors import ShieldError
from app.core.middleware import ShieldSecurityMiddleware, build_error_json
from app.modules.agent.providers.gemini import GeminiAsyncAdapter
from app.modules.agent.providers.mock import MockLLMAdapter
from app.modules.agent.providers.openai import OpenAIAsyncAdapter
from app.modules.identity.security import SlidingWindowRateLimiter
from app.modules.identity.service import ensure_trial_account
from app.modules.speech.providers.azure_tts import AzureTTSAdapter
from app.modules.speech.providers.gemini_stt import GeminiSTTAdapter
from app.modules.speech.providers.mock import MockSTTAdapter, MockTTSAdapter
from app.modules.speech.providers.openai_stt import OpenAISTTAdapter

logger = logging.getLogger("shield.startup")


def create_app(
    settings: Settings | None = None,
    *,
    use_null_pool: bool = False,
) -> FastAPI:
    resolved_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = build_async_engine(resolved_settings, use_null_pool=use_null_pool)
        provider_semaphore = asyncio.Semaphore(max(1, resolved_settings.provider_concurrency_limit))
        provider_http_client = httpx.AsyncClient(
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=4),
        )
        app.state.engine = engine
        app.state.session_factory = build_session_factory(engine)
        app.state.session_rate_limiter = SlidingWindowRateLimiter(
            max_requests=resolved_settings.session_rate_limit_max,
            window_seconds=resolved_settings.session_rate_limit_window_seconds,
        )
        app.state.tts_rate_limiter = SlidingWindowRateLimiter(
            max_requests=resolved_settings.tts_rate_limit_max,
            window_seconds=60,
        )
        app.state.provider_semaphore = provider_semaphore
        app.state.provider_http_client = provider_http_client

        if resolved_settings.provider_mode.lower() == "live":
            llm_thinking = (
                resolved_settings.gemini_thinking_level
                or resolved_settings.gemini_llm_thinking_level
            )
            stt_thinking = (
                resolved_settings.gemini_thinking_level
                or resolved_settings.gemini_stt_thinking_level
            )
            use_openai = resolved_settings.ai_provider == "openai"
            if getattr(app.state, "llm_adapter", None) is None:
                if use_openai:
                    app.state.llm_adapter = OpenAIAsyncAdapter(
                        model_id=resolved_settings.openai_llm_model,
                        api_key=resolved_settings.openai_api_key,
                        reasoning_effort=resolved_settings.openai_reasoning_effort,
                        client=provider_http_client,
                        semaphore=provider_semaphore,
                    )
                else:
                    app.state.llm_adapter = GeminiAsyncAdapter(
                        model_id=resolved_settings.gemini_llm_model,
                        api_key=resolved_settings.gemini_api_key,
                        thinking_level=llm_thinking,
                        client=provider_http_client,
                        semaphore=provider_semaphore,
                    )
            if getattr(app.state, "stt_adapter", None) is None:
                if use_openai:
                    app.state.stt_adapter = OpenAISTTAdapter(
                        model_id=resolved_settings.openai_stt_model,
                        api_key=resolved_settings.openai_api_key,
                        client=provider_http_client,
                        semaphore=provider_semaphore,
                    )
                else:
                    app.state.stt_adapter = GeminiSTTAdapter(
                        model_id=resolved_settings.gemini_stt_model,
                        api_key=resolved_settings.gemini_api_key,
                        thinking_level=stt_thinking,
                        client=provider_http_client,
                        semaphore=provider_semaphore,
                    )
            if getattr(app.state, "tts_adapter", None) is None:
                app.state.tts_adapter = AzureTTSAdapter(
                    api_key=resolved_settings.azure_speech_key,
                    region=resolved_settings.azure_speech_region,
                    voice_id=resolved_settings.azure_tts_voice,
                    client=provider_http_client,
                    semaphore=provider_semaphore,
                )
        else:
            if getattr(app.state, "llm_adapter", None) is None:
                app.state.llm_adapter = MockLLMAdapter()
            if getattr(app.state, "stt_adapter", None) is None:
                app.state.stt_adapter = MockSTTAdapter()
            if getattr(app.state, "tts_adapter", None) is None:
                app.state.tts_adapter = MockTTSAdapter()

        if resolved_settings.trial_account_enabled:
            try:
                async with app.state.session_factory() as db:
                    if await ensure_trial_account(db):
                        logger.info("trial_account_created")
            except Exception as exc:  # noqa: BLE001 - never block startup on the demo seed
                logger.warning("trial_account_seed_failed error_type=%s", type(exc).__name__)

        try:
            yield
        finally:
            await provider_http_client.aclose()
            await engine.dispose()

    docs_url = "/docs" if resolved_settings.expose_openapi else None
    redoc_url = "/redoc" if resolved_settings.expose_openapi else None
    openapi_url = "/openapi.json" if resolved_settings.expose_openapi else None

    app = FastAPI(
        title="S.H.I.E.L.D & AgentShield API",
        version="0.1.0",
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.add_middleware(ShieldSecurityMiddleware, settings=resolved_settings)

    @app.exception_handler(ShieldError)
    async def handle_shield_error(request: Request, exc: ShieldError) -> JSONResponse:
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
