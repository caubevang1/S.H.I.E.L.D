from dataclasses import dataclass
from typing import Protocol


class SpeechError(Exception):
    def __init__(self, code: str, status_code: int = 422) -> None:
        self.code = code
        self.status_code = status_code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class Transcription:
    transcript: str
    duration_ms: int


class STTProviderPort(Protocol):
    model_id: str
    provider_name: str

    async def transcribe_webm_opus(
        self,
        *,
        clip_bytes: bytes,
        timeout_seconds: float,
    ) -> str: ...


class TTSProviderPort(Protocol):
    voice_id: str
    provider_name: str

    async def synthesize_mp3(
        self,
        *,
        ssml_payload: str,
        timeout_seconds: float,
    ) -> bytes: ...
