import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from app.modules.speech.media import measure_webm_opus
from app.modules.speech.ports import SpeechError
from app.modules.speech.providers.mock import MockSTTAdapter, MockTTSAdapter
from app.modules.speech.ssml import build_safe_ssml, format_vnd_vi


def _gen_audio(tmp_path: Path, filename: str, *, duration_s: float, args: list[str]) -> bytes:
    out = tmp_path / filename
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration_s}",
            *args,
            str(out),
        ],
        check=True,
        capture_output=True,
    )
    return out.read_bytes()


def _gen_two_stream_audio(tmp_path: Path, filename: str) -> bytes:
    out = tmp_path / filename
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1.0",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=880:duration=1.0",
            "-map",
            "0:a",
            "-map",
            "1:a",
            "-c:a",
            "libopus",
            "-f",
            "webm",
            str(out),
        ],
        check=True,
        capture_output=True,
    )
    return out.read_bytes()


async def test_measure_webm_opus_valid_and_rejections(tmp_path: Path) -> None:
    valid_webm = _gen_audio(
        tmp_path,
        "valid.webm",
        duration_s=1.2,
        args=["-c:a", "libopus", "-f", "webm"],
    )
    duration_ms = await measure_webm_opus(valid_webm)
    assert 1000 <= duration_ms <= 1500

    # Matroska (.mkv) disguised as WebM must fail EBML DocType check
    mkv = _gen_audio(
        tmp_path,
        "fake.mkv",
        duration_s=1.0,
        args=["-c:a", "libopus", "-f", "matroska"],
    )
    with pytest.raises(SpeechError) as exc_mkv:
        await measure_webm_opus(mkv)
    assert exc_mkv.value.code == "AUDIO_INVALID"

    # WebM with 2 audio streams instead of 1 must fail 415 UNSUPPORTED_MEDIA_TYPE
    two_streams = _gen_two_stream_audio(tmp_path, "two_streams.webm")
    with pytest.raises(SpeechError) as exc_streams:
        await measure_webm_opus(two_streams)
    assert exc_streams.value.code == "UNSUPPORTED_MEDIA_TYPE"

    # Over 30s must fail AUDIO_TOO_LONG
    too_long = _gen_audio(
        tmp_path,
        "long.webm",
        duration_s=31.0,
        args=["-c:a", "libopus", "-b:a", "12k", "-f", "webm"],
    )
    with pytest.raises(SpeechError) as exc_long:
        await measure_webm_opus(too_long)
    assert exc_long.value.code == "AUDIO_TOO_LONG"


async def test_ssml_escaping_and_mock_speech_adapters() -> None:
    assert format_vnd_vi(15000) == "15.000"
    assert format_vnd_vi(1250000) == "1.250.000"

    ssml = build_safe_ssml("Chuyển cho An & Bình <break/> 50.000 đồng")
    root = ET.fromstring(ssml)
    voice_elem = root[0]
    assert list(voice_elem) == []
    assert voice_elem.text == "Chuyển cho An & Bình <break/> 50.000 đồng"

    stt = MockSTTAdapter()
    tts = MockTTSAdapter()
    assert await stt.transcribe_webm_opus(clip_bytes=b"abc", timeout_seconds=5.0)
    mp3 = await tts.synthesize_mp3(ssml_payload=ssml, timeout_seconds=5.0)
    assert mp3.startswith(b"ID3")
