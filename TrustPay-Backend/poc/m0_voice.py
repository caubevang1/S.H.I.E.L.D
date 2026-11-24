import json
import subprocess
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_HALF_EVEN
from tempfile import NamedTemporaryFile
from xml.sax.saxutils import escape

from m0_contacts import AuthenticatedSession

MAX_CLIP_BYTES = 10_000_000
MAX_DURATION_MS = 30_000
MAX_PACKETS = 15_001
MAX_TEXT_LENGTH = 2_000
VIETNAMESE_VOICE = "vi-VN-HoaiMyNeural"


class VoiceError(Exception):
    def __init__(self, code: str, status: int | None = None) -> None:
        self.code = code
        self.status = status
        super().__init__(code if status is None else f"{code} (HTTP {status})")


def _ebml_width(first_byte: int) -> int:
    if first_byte == 0:
        raise ValueError
    return 9 - first_byte.bit_length()


def _ebml_size(data: bytes, offset: int, limit: int) -> tuple[int, int]:
    width = _ebml_width(data[offset])
    end = offset + width
    if end > limit:
        raise ValueError
    value = int.from_bytes(data[offset:end], "big") - (1 << (width * 7))
    if value == (1 << (width * 7)) - 1:
        raise ValueError
    return value, end


def _is_webm(data: bytes) -> bool:
    # FFprobe groups Matroska and WebM under the same demuxer name. Check EBML DocType first.
    if not data.startswith(b"\x1a\x45\xdf\xa3"):
        return False
    try:
        size, offset = _ebml_size(data, 4, len(data))
        header_end = offset + size
        if header_end > min(len(data), 4096):
            return False
        doc_type = None
        while offset < header_end:
            id_end = offset + _ebml_width(data[offset])
            element_id = data[offset:id_end]
            size, start = _ebml_size(data, id_end, header_end)
            offset = start + size
            if offset > header_end:
                return False
            if element_id == b"\x42\x82":
                if doc_type is not None:
                    return False
                doc_type = data[start:offset]
        return doc_type == b"webm"
    except (IndexError, ValueError):
        return False


def measure_webm_opus(clip: bytes) -> int:
    if len(clip) > MAX_CLIP_BYTES:
        raise VoiceError("PAYLOAD_TOO_LARGE")
    if not _is_webm(clip):
        raise VoiceError("AUDIO_INVALID")

    with NamedTemporaryFile(suffix=".webm") as temporary:
        temporary.write(clip)
        temporary.flush()
        try:
            result = subprocess.run([
                "ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", "matroska",
                "-read_intervals", f"%+#{MAX_PACKETS}", "-select_streams", "a",
                "-show_streams", "-show_format", "-show_frames", "-count_packets",
                "-show_entries", "format=nb_streams:stream=codec_name,sample_rate,nb_read_packets:frame=pts_time,nb_samples",
                "-of", "json", temporary.name,
            ], capture_output=True, check=True, timeout=5)
        except FileNotFoundError:
            raise VoiceError("API_UNAVAILABLE") from None
        except (subprocess.SubprocessError, OSError):
            raise VoiceError("AUDIO_INVALID") from None
    if result.stderr:
        raise VoiceError("AUDIO_INVALID")

    try:
        metadata = json.loads(result.stdout)
        if metadata["format"]["nb_streams"] != 1:
            raise VoiceError("UNSUPPORTED_MEDIA_TYPE")
        [stream] = metadata["streams"]
        if stream["codec_name"] != "opus":
            raise VoiceError("UNSUPPORTED_MEDIA_TYPE")
        if int(stream["nb_read_packets"]) >= MAX_PACKETS:
            raise VoiceError("AUDIO_TOO_LONG")
        sample_rate = int(stream["sample_rate"])
        frames = metadata["frames"]
        if sample_rate <= 0 or not frames:
            raise VoiceError("AUDIO_INVALID")
        starts = []
        ends = []
        total_samples = 0
        for frame in frames:
            start = Decimal(frame["pts_time"])
            samples = int(frame["nb_samples"])
            if not start.is_finite() or samples <= 0:
                raise VoiceError("AUDIO_INVALID")
            starts.append(start)
            ends.append(start + Decimal(samples) / sample_rate)
            total_samples += samples
        # MediaRecorder can omit duration. Use decoded samples and the frame timestamps.
        span_ms = ((max(ends) - min(starts)) * 1000).to_integral_value(rounding=ROUND_HALF_EVEN)
        duration_ms = max(span_ms, Decimal(total_samples * 1000) / sample_rate)
        if duration_ms > MAX_DURATION_MS:
            raise VoiceError("AUDIO_TOO_LONG")
        return int(duration_ms.to_integral_value(rounding=ROUND_CEILING))
    except (KeyError, TypeError, ValueError, InvalidOperation):
        raise VoiceError("AUDIO_INVALID") from None


@dataclass(frozen=True, slots=True)
class Transcription:
    transcript: str
    duration_ms: int


def transcribe_clip(clip: bytes, stt: Callable[[bytes], str]) -> Transcription:
    duration_ms = measure_webm_opus(clip)
    transcript = stt(clip)
    if not isinstance(transcript, str):
        raise VoiceError("PROVIDER_UNAVAILABLE")
    transcript = transcript.strip()
    if not transcript:
        raise VoiceError("TRANSCRIPT_EMPTY")
    return Transcription(transcript, duration_ms)


class VoiceReview:
    """Local review state used by the PoC harness. Use a new instance after a session reset."""

    def __init__(
        self,
        transcribe: Callable[[bytes], Awaitable[Transcription]],
        send_chat: Callable[[str], Awaitable[None]],
    ) -> None:
        self._transcribe = transcribe
        self._send_chat = send_chat
        self._revision = 0
        self._clip: bytes | None = None
        self._text = ""
        self._sending = False

    @property
    def text(self) -> str:
        return self._text

    def stage_clip(self, clip: bytes) -> None:
        self.discard()
        self._clip = clip

    def discard(self) -> None:
        self._revision += 1
        self._clip = None
        self._text = ""

    def edit(self, text: str) -> None:
        self._revision += 1
        self._text = text

    async def transcribe(self) -> Transcription | None:
        clip = self._clip
        if clip is None:
            return None
        self._clip = None
        revision = self._revision
        try:
            result = await self._transcribe(clip)
        except VoiceError:
            if revision != self._revision:
                return None
            raise
        if revision != self._revision:
            return None
        self._text = result.transcript
        return result

    async def send(self) -> bool:
        text = self._text.strip()
        if self._sending or not text:
            return False
        if len(text) > MAX_TEXT_LENGTH:
            raise VoiceError("CHAT_TEXT_TOO_LONG")

        self._clip = None
        self._revision += 1
        revision = self._revision
        self._sending = True
        try:
            await self._send_chat(text)
            if revision == self._revision:
                self._text = ""
        finally:
            self._sending = False
        return True


@dataclass(frozen=True, slots=True)
class SpeechSource:
    text: str
    current: bool = True


def synthesize_response(
    responses: Mapping[AuthenticatedSession, Mapping[str, SpeechSource]],
    session: AuthenticatedSession,
    response_id: str,
    tts: Callable[[str], bytes],
) -> bytes:
    source = responses.get(session, {}).get(response_id)
    if source is None:
        raise VoiceError("RESOURCE_NOT_FOUND")
    if not source.current:
        raise VoiceError("SPEECH_SOURCE_STALE")
    ssml = (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="vi-VN">'
        f'<voice name="{VIETNAMESE_VOICE}">{escape(source.text)}</voice></speak>'
    )
    return tts(ssml)
