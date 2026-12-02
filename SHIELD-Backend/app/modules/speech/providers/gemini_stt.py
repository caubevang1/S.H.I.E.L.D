from __future__ import annotations

import asyncio
import base64
import json
import re
import time
from typing import Any

import httpx

from app.core.errors import TrustPayError
from app.modules.agent.prompts import STT_PROMPT
from app.modules.agent.providers.gemini import build_thinking_config

_MODEL_ID_RE = re.compile(r"^gemini-[a-z0-9][a-z0-9.-]{0,79}$")
_MAX_STT_RESPONSE_BYTES = 64 * 1024
_GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
_STT_RESPONSE_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {"transcript": {"type": "string"}},
    "required": ["transcript"],
    "additionalProperties": False,
}


class GeminiSTTAdapter:
    """Async Google Gemini STT adapter using inline WebM/Opus audio (Doc 13 §13.3.2)."""

    provider_name = "google-gemini-stt"

    def __init__(
        self,
        *,
        model_id: str,
        api_key: str,
        thinking_level: str = "",
        client: httpx.AsyncClient | None = None,
        semaphore: asyncio.Semaphore | None = None,
    ) -> None:
        normalized_model = model_id.removeprefix("models/").strip()
        if not _MODEL_ID_RE.fullmatch(normalized_model):
            raise ValueError(f"Invalid Gemini STT model ID: {model_id!r}")
        if not api_key.strip():
            raise ValueError("Gemini API key must not be empty")
        self.model_id = normalized_model
        self._api_key = api_key.strip()
        self._thinking_level = thinking_level
        self._client = client
        self._semaphore = semaphore
        self._endpoint = f"{_GEMINI_BASE}/{self.model_id}:generateContent"

    async def transcribe_webm_opus(
        self,
        *,
        clip_bytes: bytes,
        timeout_seconds: float,
    ) -> str:
        gen_config: dict[str, Any] = {
            "responseMimeType": "application/json",
            "responseJsonSchema": _STT_RESPONSE_SCHEMA,
            "maxOutputTokens": 1024,
            "temperature": 0.0,
        }
        thinking_cfg = build_thinking_config(self._thinking_level)
        if thinking_cfg is not None:
            gen_config["thinkingConfig"] = thinking_cfg

        encoded_audio = base64.b64encode(clip_bytes).decode("ascii")
        request_body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": STT_PROMPT.text}]},
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {
                            "inlineData": {
                                "mimeType": "audio/webm",
                                "data": encoded_audio,
                            }
                        }
                    ],
                }
            ],
            "generationConfig": gen_config,
        }
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
        }

        async def _call(effective_timeout: float) -> httpx.Response:
            if self._client is not None:
                return await self._client.post(
                    self._endpoint,
                    headers=headers,
                    json=request_body,
                    timeout=effective_timeout,
                )
            async with httpx.AsyncClient(timeout=effective_timeout) as transient_client:
                return await transient_client.post(
                    self._endpoint,
                    headers=headers,
                    json=request_body,
                    timeout=effective_timeout,
                )

        deadline = time.monotonic() + timeout_seconds
        try:
            async with asyncio.timeout(timeout_seconds):
                if self._semaphore is not None:
                    async with self._semaphore:
                        remaining = max(0.05, deadline - time.monotonic())
                        resp = await _call(remaining)
                else:
                    resp = await _call(timeout_seconds)
        except (TimeoutError, httpx.TimeoutException):
            raise TrustPayError(
                status_code=503,
                code="PROVIDER_TIMEOUT",
                message=(
                    "Chuyển giọng nói thành chữ quá thời gian chờ. "
                    "Bạn hãy thử nói lại hoặc gõ chữ."
                ),
            ) from None
        except httpx.HTTPError:
            raise TrustPayError(
                status_code=503,
                code="PROVIDER_UNAVAILABLE",
                message="Dịch vụ nhận dạng giọng nói tạm thời không khả dụng.",
            ) from None

        if resp.status_code != 200 or len(resp.content) > _MAX_STT_RESPONSE_BYTES:
            raise TrustPayError(
                status_code=503,
                code="PROVIDER_UNAVAILABLE",
                message="Dịch vụ nhận dạng giọng nói tạm thời không khả dụng.",
            )

        try:
            decoded = resp.json()
            candidates = decoded["candidates"]
            if not isinstance(candidates, list) or len(candidates) != 1:
                raise ValueError("Expected single candidate")
            candidate = candidates[0]
            if candidate.get("finishReason") != "STOP":
                raise ValueError("Non-STOP finishReason")
            parts = candidate["content"]["parts"]
            raw_json = "".join(
                part["text"]
                for part in parts
                if isinstance(part, dict)
                and not part.get("thought")
                and isinstance(part.get("text"), str)
            )
            parsed = json.loads(raw_json)
            if (
                not isinstance(parsed, dict)
                or set(parsed.keys()) != {"transcript"}
                or not isinstance(parsed["transcript"], str)
            ):
                raise ValueError("Invalid STT JSON shape")
            return parsed["transcript"]
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            raise TrustPayError(
                status_code=503,
                code="PROVIDER_UNAVAILABLE",
                message="Phản hồi nhận dạng giọng nói không đúng định dạng.",
            ) from None
