import json
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import Settings

MAX_JSON_BODY_BYTES = 32_768
MAX_MULTIPART_BODY_BYTES = 10_065_536
BODYLESS_MUTATION_PATHS = frozenset({
    "/api/v1/demo/sessions",
    "/api/v1/demo/reset",
    "/api/v1/auth/logout",
    "/api/v1/conversations",
})

logger = logging.getLogger("trustpay.http")


def build_error_json(
    *,
    request_id: str,
    status_code: int,
    code: str,
    message: str,
    details: list[dict[str, str]] | None = None,
    retry_after: int | None = None,
    confirmation: dict[str, object] | None = None,
) -> JSONResponse:
    error_payload: dict[str, object] = {
        "code": code,
        "message": message,
        "details": details or [],
    }
    if confirmation is not None:
        error_payload["confirmation"] = confirmation
    headers = {
        "X-Request-Id": request_id,
        "Cache-Control": "no-store",
    }
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return JSONResponse(
        status_code=status_code,
        content={"error": error_payload, "meta": {"requestId": request_id}},
        headers=headers,
    )


class TrustPaySecurityMiddleware(BaseHTTPMiddleware):
    """Enforce X-Request-Id, Cache-Control: no-store, CSRF Origin/header, and body limits."""

    def __init__(self, app: object, settings: Settings) -> None:
        super().__init__(app)  # type: ignore[arg-type]
        self._settings = settings

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = str(uuid4())
        request.state.request_id = request_id
        started = time.monotonic()
        path = request.url.path
        method = request.method.upper()

        if method in {"POST", "PATCH", "PUT", "DELETE"}:
            origin = request.headers.get("origin")
            csrf_header = request.headers.get("x-trustpay-request")
            if (
                not origin
                or origin == "null"
                or origin not in self._settings.allowed_origins
                or csrf_header != "web"
            ):
                return self._finish_logged(
                    request_id,
                    method,
                    path,
                    started,
                    build_error_json(
                        request_id=request_id,
                        status_code=403,
                        code="CSRF_REJECTED",
                        message="Yêu cầu không hợp lệ về nguồn gốc hoặc thiếu header bảo vệ.",
                    ),
                    reason_code="CSRF_REJECTED",
                )

            content_length_raw = request.headers.get("content-length")
            max_bytes = (
                MAX_MULTIPART_BODY_BYTES
                if path == "/api/v1/voice/transcriptions"
                else MAX_JSON_BODY_BYTES
            )
            if content_length_raw is not None:
                try:
                    content_length = int(content_length_raw)
                except ValueError:
                    return self._finish_logged(
                        request_id,
                        method,
                        path,
                        started,
                        build_error_json(
                            request_id=request_id,
                            status_code=400,
                            code="INVALID_REQUEST",
                            message="Content-Length không hợp lệ.",
                        ),
                        reason_code="INVALID_REQUEST",
                    )
                if content_length > max_bytes:
                    return self._finish_logged(
                        request_id,
                        method,
                        path,
                        started,
                        build_error_json(
                            request_id=request_id,
                            status_code=413,
                            code="PAYLOAD_TOO_LARGE",
                            message="Dung lượng yêu cầu vượt quá giới hạn cho phép.",
                        ),
                        reason_code="PAYLOAD_TOO_LARGE",
                    )

            if path in BODYLESS_MUTATION_PATHS:
                body = await request.body()
                if body:
                    return self._finish_logged(
                        request_id,
                        method,
                        path,
                        started,
                        build_error_json(
                            request_id=request_id,
                            status_code=400,
                            code="INVALID_REQUEST",
                            message="Endpoint này không nhận nội dung body.",
                            details=[{"field": "body", "issue": "EXPECTED_EMPTY_BODY"}],
                        ),
                        reason_code="INVALID_REQUEST",
                    )
            elif path != "/api/v1/voice/transcriptions":
                body = await request.body()
                if len(body) > MAX_JSON_BODY_BYTES:
                    return self._finish_logged(
                        request_id,
                        method,
                        path,
                        started,
                        build_error_json(
                            request_id=request_id,
                            status_code=413,
                            code="PAYLOAD_TOO_LARGE",
                            message="Dung lượng JSON vượt quá 32.768 byte.",
                        ),
                        reason_code="PAYLOAD_TOO_LARGE",
                    )

        response = await call_next(request)
        response.headers["X-Request-Id"] = request_id
        response.headers["Cache-Control"] = "no-store"
        return self._finish_logged(request_id, method, path, started, response)

    def _finish_logged(
        self,
        request_id: str,
        method: str,
        path: str,
        started: float,
        response: Response,
        reason_code: str | None = None,
    ) -> Response:
        duration_ms = int((time.monotonic() - started) * 1000)
        log_record = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": "INFO" if response.status_code < 500 else "ERROR",
            "event": "http_request",
            "request_id": request_id,
            "method": method,
            "route": path,
            "status": response.status_code,
            "duration_ms": duration_ms,
            "reason_code": reason_code,
        }
        logger.info(json.dumps(log_record, separators=(",", ":")))
        return response
