from __future__ import annotations

import asyncio
import re
import time
from typing import Any

import httpx
from app.core.errors import TrustPayError

_MODEL_ID_RE = re.compile(r"^gemini-[a-z0-9][a-z0-9.-]{0,79}$")
_MAX_RESPONSE_BYTES = 128 * 1024
_GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


def build_thinking_config(thinking_level: str) -> dict[str, object] | None:
    level = thinking_level.strip().upper()
    if not level:
        return None
    if level in {"OFF", "NONE", "0"}:
        return {"thinkingBudget": 0}
    if level in {"MINIMAL", "LOW", "MEDIUM", "HIGH"}:
        return {"thinkingLevel": level}
    return None


def _sanitize_schema_for_gemini(node: object) -> object:
    """Strip schema keywords unsupported by Gemini responseJsonSchema if present."""
    if isinstance(node, list):
        return [_sanitize_schema_for_gemini(item) for item in node]
    if isinstance(node, dict):
        cleaned: dict[str, object] = {}
        for k, v in node.items():
            if k in {"$schema", "$id", "title"}:
                continue
            cleaned[k] = _sanitize_schema_for_gemini(v)
        return cleaned
    return node


class GeminiAsyncAdapter:
    """Async Google Gemini REST adapter implementing LLMProviderPort (Doc 12 §12.7.2)."""

    provider_name = "google-gemini"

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
            raise ValueError(f"Invalid Gemini model ID: {model_id!r}")
        if not api_key.strip():
            raise ValueError("Gemini API key must not be empty")
        self.model_id = normalized_model
        self._api_key = api_key.strip()
        self._thinking_level = thinking_level
        self._client = client
        self._semaphore = semaphore
        self._endpoint = f"{_GEMINI_BASE}/{self.model_id}:generateContent"

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_payload: str,
        json_schema: dict[str, object],
        max_output_tokens: int,
        timeout_seconds: float,
    ) -> str:
        gen_config: dict[str, Any] = {
            "responseMimeType": "application/json",
            "maxOutputTokens": max_output_tokens,
            "temperature": 0.0,
        }
        if json_schema:
            gen_config["responseJsonSchema"] = _sanitize_schema_for_gemini(json_schema)
        thinking_cfg = build_thinking_config(self._thinking_level)
        if thinking_cfg is not None:
            gen_config["thinkingConfig"] = thinking_cfg

        request_body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_payload}]}],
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
            raise TimeoutError("Gemini request timed out") from None
        except httpx.HTTPError:
            raise TrustPayError(
                status_code=503,
                code="PROVIDER_UNAVAILABLE",
                message="Không thể kết nối tới dịch vụ AI.",
            ) from None

        if resp.status_code != 200:
            raise TrustPayError(
                status_code=503,
                code="PROVIDER_UNAVAILABLE",
                message="Nhà cung cấp AI tạm thời không khả dụng.",
            )
        if len(resp.content) > _MAX_RESPONSE_BYTES:
            raise TrustPayError(
                status_code=503,
                code="AGENT_OUTPUT_INVALID",
                message="Phản hồi từ trợ lý AI vượt quá giới hạn an toàn.",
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
            output = "".join(
                part["text"]
                for part in parts
                if isinstance(part, dict)
                and not part.get("thought")
                and isinstance(part.get("text"), str)
            )
            if not output:
                raise ValueError("Empty text output")
        except (KeyError, TypeError, ValueError):
            raise TrustPayError(
                status_code=503,
                code="AGENT_OUTPUT_INVALID",
                message="Đầu ra từ trợ lý AI không đạt chuẩn cấu trúc an toàn.",
            ) from None

        return output
