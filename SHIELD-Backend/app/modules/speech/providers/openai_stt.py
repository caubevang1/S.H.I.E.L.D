from __future__ import annotations

import asyncio
import re
import time

import httpx

from app.core.errors import ShieldError

_MODEL_ID_RE = re.compile(r"^gpt-[a-z0-9][a-z0-9.-]{0,79}$")
_MAX_STT_RESPONSE_BYTES = 64 * 1024
_MAX_TRANSCRIPT_CHARS = 2000
_OPENAI_TRANSCRIPTIONS_URL = "https://api.openai.com/v1/audio/transcriptions"


class OpenAISTTAdapter:
    """Async OpenAI transcription adapter for WebM/Opus clips (Doc 13 §13.3.2)."""

    provider_name = "openai-stt"

    def __init__(
        self,
        *,
        model_id: str,
        api_key: str,
        client: httpx.AsyncClient | None = None,
        semaphore: asyncio.Semaphore | None = None,
    ) -> None:
        normalized_model = model_id.strip()
        if not _MODEL_ID_RE.fullmatch(normalized_model):
            raise ValueError(f"Invalid OpenAI STT model ID: {model_id!r}")
        if not api_key.strip():
            raise ValueError("OpenAI API key must not be empty")
        self.model_id = normalized_model
        self._api_key = api_key.strip()
        self._client = client
        self._semaphore = semaphore

    async def transcribe_webm_opus(
        self,
        *,
        clip_bytes: bytes,
        timeout_seconds: float,
    ) -> str:
        files = {"file": ("clip.webm", clip_bytes, "audio/webm")}
        data = {"model": self.model_id, "language": "vi", "response_format": "json"}
        headers = {"Authorization": f"Bearer {self._api_key}"}

        async def _call(effective_timeout: float) -> httpx.Response:
            if self._client is not None:
                return await self._client.post(
                    _OPENAI_TRANSCRIPTIONS_URL,
                    headers=headers,
                    files=files,
                    data=data,
                    timeout=effective_timeout,
                )
            async with httpx.AsyncClient(timeout=effective_timeout) as transient_client:
                return await transient_client.post(
                    _OPENAI_TRANSCRIPTIONS_URL,
                    headers=headers,
                    files=files,
                    data=data,
                    timeout=effective_timeout,
                )

        deadline = time.monotonic() + timeout_seconds
        try:
            async with asyncio.timeout(timeout_seconds):
                if self._semaphore is not None:
                    async with self._semaphore:
                        resp = await _call(max(0.05, deadline - time.monotonic()))
                else:
                    resp = await _call(timeout_seconds)
        except (TimeoutError, httpx.TimeoutException):
            raise ShieldError(
                status_code=503,
                code="PROVIDER_TIMEOUT",
                message=(
                    "Chuyển giọng nói thành chữ quá thời gian chờ. "
                    "Bạn hãy thử nói lại hoặc gõ chữ."
                ),
            ) from None
        except httpx.HTTPError:
            raise ShieldError(
                status_code=503,
                code="PROVIDER_UNAVAILABLE",
                message="Dịch vụ nhận dạng giọng nói tạm thời không khả dụng.",
            ) from None

        if resp.status_code != 200 or len(resp.content) > _MAX_STT_RESPONSE_BYTES:
            raise ShieldError(
                status_code=503,
                code="PROVIDER_UNAVAILABLE",
                message="Dịch vụ nhận dạng giọng nói tạm thời không khả dụng.",
            )

        try:
            decoded = resp.json()
            transcript = decoded["text"]
            if not isinstance(transcript, str) or len(transcript) > _MAX_TRANSCRIPT_CHARS:
                raise ValueError("Invalid transcript")
            return transcript.strip()
        except (KeyError, TypeError, ValueError):
            raise ShieldError(
                status_code=503,
                code="PROVIDER_UNAVAILABLE",
                message="Phản hồi nhận dạng giọng nói không đúng định dạng.",
            ) from None
