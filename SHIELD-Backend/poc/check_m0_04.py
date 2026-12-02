import argparse
import asyncio
import json
import os
import re
import shlex
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile
from unicodedata import normalize

from check_m0_02 import FIXTURE_PATH, REPO_ROOT
from m0_contacts import AuthenticatedSession
from m0_voice import (
    MAX_CLIP_BYTES,
    VIETNAMESE_VOICE,
    SpeechSource,
    Transcription,
    VoiceError,
    VoiceReview,
    synthesize_response,
    transcribe_clip,
)
from voice_providers import DEFAULT_GEMINI_STT_MODEL, STT_MODEL, AzureSynthesizer, GeminiTranscriber, OpenAITranscriber

CONFIG_NAMES = {"GEMINI_API_KEY", "GEMINI_STT_MODEL", "OPENAI_API_KEY", "AZURE_SPEECH_KEY", "AZURE_SPEECH_REGION"}


def load_config() -> dict[str, str]:
    values = {}
    env_file = REPO_ROOT / ".env"
    try:
        lines = env_file.read_text(encoding="utf-8-sig").splitlines() if env_file.exists() else []
        for line in lines:
            assignment = line.strip().removeprefix("export ")
            name, separator, value = assignment.partition("=")
            name = name.strip()
            if separator and name in CONFIG_NAMES:
                parts = shlex.split(value, comments=True)
                if name in values or len(parts) > 1:
                    raise ValueError
                values[name] = parts[0] if parts else ""
    except (OSError, ValueError):
        raise VoiceError("VOICE_CONFIG_INVALID") from None
    values.update({name: os.environ[name] for name in CONFIG_NAMES if name in os.environ})
    return values


async def check_review(clip: bytes, result: Transcription, edited_text: str) -> None:
    messages = []

    async def cached_transcription(_: bytes) -> Transcription:
        return result

    async def chat_sink(text: str) -> None:
        messages.append(text)

    discarded = VoiceReview(cached_transcription, chat_sink)
    discarded.stage_clip(clip)
    await discarded.transcribe()
    discarded.discard()
    if discarded.text or await discarded.send() or messages:
        raise VoiceError("REVIEW_DISCARD_MISMATCH")

    reviewed = VoiceReview(cached_transcription, chat_sink)
    reviewed.stage_clip(clip)
    await reviewed.transcribe()
    reviewed.edit(edited_text)
    if messages or not await reviewed.send() or messages != [edited_text]:
        raise VoiceError("REVIEW_SEND_MISMATCH")
    print("M0-VOICE-REVIEW-LIVE | Đạt (harness) | bỏ: 0 tin | sửa rồi gửi: 1 tin")


def live_stt(clip_path: Path, provider: Callable[[bytes], str], model: str, voice_fixture: dict) -> int:
    print(f"Gửi một clip demo WebM/Opus đến {model} để phiên âm.", flush=True)
    with clip_path.open("rb") as file:
        clip = file.read(MAX_CLIP_BYTES + 1)
    result = transcribe_clip(clip, provider)
    text = normalize("NFC", result.transcript).casefold()
    name_ok = bool(re.search(r"\bcho\s+an\b(?=[\s,.!?]*(?:\d|năm mươi\b|$))", text))
    amount_ok = bool(re.search(r"\b(?:50[., ]?000|(?:50|năm mươi)\s+ngh[ìà]n)\b(?![., ]\d)", text))
    status = "Đạt" if name_ok and amount_ok else "Không đạt"
    print(f"M0-VOICE-STT-LIVE | {status} | {result.duration_ms} ms | An: {name_ok} | 50.000 VND: {amount_ok}")
    asyncio.run(check_review(clip, result, voice_fixture["stt"]["editedTranscript"]))
    return 0 if name_ok and amount_ok else 1


def play_mp3(audio: bytes, player: str) -> None:
    with NamedTemporaryFile(suffix=".mp3") as temporary:
        temporary.write(audio)
        temporary.flush()
        subprocess.run([player, temporary.name], check=True, timeout=30)


def live_tts(provider: AzureSynthesizer, voice_fixture: dict, player: str) -> int:
    if shutil.which(player) is None:
        raise VoiceError("LOCAL_PLAYER_NOT_AVAILABLE")
    session = AuthenticatedSession()
    samples = voice_fixture["tts"]["samples"]
    sources = {session: {str(sample["amountVnd"]): SpeechSource(sample["text"]) for sample in samples}}
    print(f"Gửi hai câu demo từ fixture đến Azure Speech ({VIETNAMESE_VOICE}).", flush=True)
    status = 0
    for sample in samples:
        response_id = str(sample["amountVnd"])
        label = f"M0-VOICE-TTS-LIVE-{sample['amountVnd'] // 1000}K"
        try:
            mp3 = synthesize_response(sources, session, response_id, provider)
            print(f"{label} | phát mẫu đối chiếu “{sample['text']}”", flush=True)
            play_mp3(mp3, player)
        except VoiceError as error:
            print(f"{label} | Dừng | {error}")
            return 1
        except (OSError, subprocess.SubprocessError):
            print(f"{label} | Không phát được | LOCAL_FILE_OR_PLAYBACK_ERROR")
            status = 1
        else:
            print(f"{label} | đã phát MP3 | cần ghi kết quả nghe tên và số tiền", flush=True)
    return status


def main() -> int:
    parser = argparse.ArgumentParser(description="Kiểm tra provider STT/TTS M0-04 với dữ liệu demo.")
    parser.add_argument("mode", choices=("preflight-stt", "preflight-tts", "live-stt", "live-tts"))
    parser.add_argument("--clip", type=Path, help="Clip WebM/Opus demo đã được phép gửi đến provider STT")
    parser.add_argument("--stt-provider", choices=("gemini", "openai"), default="gemini")
    parser.add_argument("--model", help="Ghi đè model Gemini cho lượt STT này")
    parser.add_argument("--player", default="afplay", help="Trình phát MP3 để nghe hai mẫu Azure")
    args = parser.parse_args()
    if (args.mode == "live-stt") != (args.clip is not None):
        parser.error("--clip bắt buộc và chỉ dùng với live-stt")
    if args.model and (not args.mode.endswith("stt") or args.stt_provider != "gemini"):
        parser.error("--model chỉ dùng với STT Gemini")

    try:
        config = load_config()
        if args.mode.endswith("stt"):
            if args.stt_provider == "gemini":
                model = args.model or config.get("GEMINI_STT_MODEL") or DEFAULT_GEMINI_STT_MODEL
                provider = GeminiTranscriber(config.get("GEMINI_API_KEY", ""), model)
            else:
                model = STT_MODEL
                provider = OpenAITranscriber(config.get("OPENAI_API_KEY", ""))
            provider.check_model()
            print(f"Preflight STT | Có quyền đọc metadata {model}")
            if args.mode == "live-stt":
                fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
                return live_stt(args.clip, provider, model, fixture["voice"])
        else:
            provider = AzureSynthesizer(config.get("AZURE_SPEECH_KEY", ""), config.get("AZURE_SPEECH_REGION", ""))
            provider.check_voice()
            print(f"Preflight TTS | Có quyền đọc danh sách giọng và có {VIETNAMESE_VOICE}")
            if args.mode == "live-tts":
                fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
                return live_tts(provider, fixture["voice"], args.player)
    except VoiceError as error:
        print(f"{args.mode} | Dừng | {error}")
        return 1
    except (OSError, subprocess.SubprocessError):
        print(f"{args.mode} | Dừng | LOCAL_FILE_OR_PLAYBACK_ERROR")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
