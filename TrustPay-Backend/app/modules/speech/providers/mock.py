from app.modules.speech.ssml import VIETNAMESE_VOICE


class MockSTTAdapter:
    model_id = "mock-stt-vi-v1"
    provider_name = "mock"

    async def transcribe_webm_opus(
        self,
        *,
        clip_bytes: bytes,
        timeout_seconds: float,
    ) -> str:
        return "Chuyển cho mẹ 500 nghìn"


class MockTTSAdapter:
    voice_id = VIETNAMESE_VOICE
    provider_name = "mock"

    async def synthesize_mp3(
        self,
        *,
        ssml_payload: str,
        timeout_seconds: float,
    ) -> bytes:
        # Minimal valid MPEG-1 Layer 3 frame header bytes for deterministic offline mock tests.
        return b"ID3\x04\x00\x00\x00\x00\x00\x00\xff\xfb\x90\x00" + b"\x00" * 128
