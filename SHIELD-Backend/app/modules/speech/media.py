import asyncio
import json
import subprocess
from decimal import ROUND_CEILING, ROUND_HALF_EVEN, Decimal, InvalidOperation
from pathlib import Path
from tempfile import NamedTemporaryFile

from app.modules.speech.ports import SpeechError

MAX_CLIP_BYTES = 10_000_000
MAX_DURATION_MS = 30_000
MAX_PACKETS = 15_001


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


def is_valid_webm_ebml(data: bytes) -> bool:
    """Verify EBML header and DocType == b'webm' inside first 4096 bytes."""
    if not data.startswith(b"\x1a\x45\xdf\xa3"):
        return False
    try:
        size, offset = _ebml_size(data, 4, len(data))
        header_end = offset + size
        if header_end > min(len(data), 4096):
            return False
        doc_type: bytes | None = None
        while offset < header_end:
            id_end = offset + _ebml_width(data[offset])
            element_id = data[offset:id_end]
            elem_size, start = _ebml_size(data, id_end, header_end)
            offset = start + elem_size
            if offset > header_end:
                return False
            if element_id == b"\x42\x82":
                if doc_type is not None:
                    return False
                doc_type = data[start:offset]
        return doc_type == b"webm"
    except (IndexError, ValueError):
        return False


def _probe_webm_sync(clip: bytes) -> int:
    if len(clip) > MAX_CLIP_BYTES:
        raise SpeechError("PAYLOAD_TOO_LARGE", status_code=413)
    if not is_valid_webm_ebml(clip):
        raise SpeechError("AUDIO_INVALID", status_code=422)

    temp_path: Path | None = None
    try:
        with NamedTemporaryFile(suffix=".webm", delete=False) as tmp:
            tmp.write(clip)
            tmp.flush()
            temp_path = Path(tmp.name)

        try:
            result = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "file",
                    "-f",
                    "matroska",
                    "-read_intervals",
                    f"%+#{MAX_PACKETS}",
                    "-select_streams",
                    "a",
                    "-show_streams",
                    "-show_format",
                    "-show_frames",
                    "-count_packets",
                    "-show_entries",
                    (
                        "format=nb_streams:"
                        "stream=codec_name,sample_rate,nb_read_packets:"
                        "frame=pts_time,nb_samples"
                    ),
                    "-of",
                    "json",
                    str(temp_path),
                ],
                capture_output=True,
                check=True,
                timeout=5,
            )
        except FileNotFoundError:
            raise SpeechError("API_UNAVAILABLE", status_code=503) from None
        except (subprocess.SubprocessError, OSError):
            raise SpeechError("AUDIO_INVALID", status_code=422) from None
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink(missing_ok=True)

    if result.stderr:
        raise SpeechError("AUDIO_INVALID", status_code=422)

    try:
        metadata = json.loads(result.stdout)
        if metadata["format"]["nb_streams"] != 1:
            raise SpeechError("UNSUPPORTED_MEDIA_TYPE", status_code=415)
        [stream] = metadata["streams"]
        if stream["codec_name"] != "opus":
            raise SpeechError("UNSUPPORTED_MEDIA_TYPE", status_code=415)
        if int(stream["nb_read_packets"]) >= MAX_PACKETS:
            raise SpeechError("AUDIO_TOO_LONG", status_code=422)
        sample_rate = int(stream["sample_rate"])
        frames = metadata["frames"]
        if sample_rate <= 0 or not frames:
            raise SpeechError("AUDIO_INVALID", status_code=422)
        starts: list[Decimal] = []
        ends: list[Decimal] = []
        total_samples = 0
        for frame in frames:
            start = Decimal(frame["pts_time"])
            samples = int(frame["nb_samples"])
            if not start.is_finite() or samples <= 0:
                raise SpeechError("AUDIO_INVALID", status_code=422)
            starts.append(start)
            ends.append(start + Decimal(samples) / sample_rate)
            total_samples += samples
        span_ms = ((max(ends) - min(starts)) * 1000).to_integral_value(rounding=ROUND_HALF_EVEN)
        duration_ms = max(span_ms, Decimal(total_samples * 1000) / sample_rate)
        if duration_ms <= 0:
            raise SpeechError("AUDIO_INVALID", status_code=422)
        if duration_ms > MAX_DURATION_MS:
            raise SpeechError("AUDIO_TOO_LONG", status_code=422)
        return int(duration_ms.to_integral_value(rounding=ROUND_CEILING))
    except SpeechError:
        raise
    except (KeyError, TypeError, ValueError, InvalidOperation):
        raise SpeechError("AUDIO_INVALID", status_code=422) from None


async def measure_webm_opus(clip: bytes) -> int:
    """Async wrapper running ffprobe outside FastAPI's event loop."""
    return await asyncio.to_thread(_probe_webm_sync, clip)
