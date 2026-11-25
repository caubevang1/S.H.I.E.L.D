from __future__ import annotations

import asyncio
import re
import time

import httpx

from app.core.errors import TrustPayError
from app.modules.speech.ssml import VIETNAMESE_VOICE

_REGION_RE = re.compile(r"^[a-z0-9]{2,32}$")
_AZURE_MP3_FORMAT = "audio-24khz-48kbitrate-mono-mp3"
_MAX_MP3_BYTES = 1_048_576


class AzureTTSAdapter:
    """Async Azure Speech REST TTS adapter implementing TTSProviderPort (Doc 13 §13.4.2)."""

    provider_name = "azure-speech-tts"

    def __init__(
        self,
        *,
        api_key: str,
        region: str,
        voice_id: str = VIETNAMESE_VOICE,
        client: httpx.AsyncClient | None = None,
        semaphore: asyncio.Semaphore | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("Azure Speech API key must not be empty")
        if not _REGION_RE.fullmatch(region.strip()):
            raise ValueError(f"Invalid Azure Speech region: {region!r}")
        self.voice_id = voice_id.strip() or VIETNAMESE_VOICE
        self._api_key = api_key.strip()
        self._endpoint = f"https://{region.strip()}.tts.speech.microsoft.com/cognitiveservices/v1"
        self._client = client
        self._semaphore = semaphore

    async def synthesize_mp3(
        self,
        *,
        ssml_payload: str,
        timeout_seconds: float,
    ) -> bytes:
        headers = {
            "Ocp-Apim-Subscription-Key": self._api_key,
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": _AZURE_MP3_FORMAT,
            "User-Agent": "TrustPay-Backend",
        }
        payload_bytes = ssml_payload.encode("utf-8")

        async def _call(effective_timeout: float) -> httpx.Response:
            if self._client is not None:
                return await self._client.post(
                    self._endpoint,
                    headers=headers,
                    content=payload_bytes,
                    timeout=effective_timeout,
                )
            async with httpx.AsyncClient(timeout=effective_timeout) as transient_client:
                return await transient_client.post(
                    self._endpoint,
                    headers=headers,
                    content=payload_bytes,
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
                message="Tổng hợp giọng đọc quá thời gian chờ. Bạn hãy xem nội dung văn bản.",
            ) from None
        except httpx.HTTPError:
            raise TrustPayError(
                status_code=503,
                code="PROVIDER_UNAVAILABLE",
                message="Dịch vụ giọng đọc tổng hợp tạm thời không khả dụng.",
            ) from None

        if resp.status_code != 200:
            raise TrustPayError(
                status_code=503,
                code="PROVIDER_UNAVAILABLE",
                message="Dịch vụ giọng đọc tổng hợp tạm thời không khả dụng.",
            )

        mime = (resp.headers.get("content-type") or "").split(";", 1)[0].strip().casefold()
        if mime != "audio/mpeg":
            raise TrustPayError(
                status_code=503,
                code="PROVIDER_UNAVAILABLE",
                message="Định dạng âm thanh trả về từ dịch vụ giọng đọc không hợp lệ.",
            )
        if not resp.content or len(resp.content) > _MAX_MP3_BYTES:
            raise TrustPayError(
                status_code=503,
                code="PROVIDER_UNAVAILABLE",
                message="Dung lượng âm thanh trả về vượt quá giới hạn cho phép.",
            )
        return resp.content
