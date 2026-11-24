import asyncio
import json
import subprocess
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch
from xml.etree import ElementTree

from check_m0_02 import FIXTURE_PATH
from m0_contacts import AuthenticatedSession
from m0_voice import (
    MAX_CLIP_BYTES,
    VIETNAMESE_VOICE,
    SpeechSource,
    Transcription,
    VoiceError,
    VoiceReview,
    measure_webm_opus,
    synthesize_response,
    transcribe_clip,
)
from voice_providers import AZURE_MP3_FORMAT, STT_MODEL, AzureSynthesizer, GeminiTranscriber, OpenAITranscriber


class VoiceFlowTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with TemporaryDirectory(prefix="trustpay-m004-test-") as directory:
            for name, duration, container, codec in (
                ("clip", 1, "webm", "libopus"),
                ("limit", 30, "webm", "libopus"),
                ("long", 31, "webm", "libopus"),
                ("matroska", 1, "mka", "libopus"),
                ("vorbis", 1, "webm", "vorbis"),
            ):
                target = Path(directory) / f"{name}.{container}"
                channels = "stereo" if codec == "vorbis" else "mono"
                subprocess.run([
                    "ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"anullsrc=r=48000:cl={channels}", "-t",
                    str(duration), "-c:a", codec, "-strict", "-2", "-live", "1", str(target),
                ], check=True, timeout=10)
                setattr(cls, name, target.read_bytes())

    def setUp(self) -> None:
        fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        self.before = deepcopy(fixture)
        self.addCleanup(lambda: self.assertEqual(fixture, self.before))
        self.voice = fixture["voice"]
        self.stt = Mock(return_value=self.voice["stt"]["transcript"])
        self.chat = AsyncMock()
        self.review = VoiceReview(self.transcribe, self.chat)

    async def transcribe(self, clip: bytes) -> Transcription:
        return await asyncio.to_thread(transcribe_clip, clip, self.stt)

    def messages(self) -> list[str]:
        return [sent.args[0] for sent in self.chat.await_args_list]

    async def preview(self) -> None:
        self.review.stage_clip(self.clip)
        await self.review.transcribe()

    async def test_review_01_stage_preview_and_edit_do_not_send(self) -> None:
        self.review.stage_clip(self.clip)
        self.stt.assert_not_called()
        self.chat.assert_not_awaited()
        result = await self.review.transcribe()
        self.assertEqual(result, Transcription(self.voice["stt"]["transcript"], 1000))
        self.stt.assert_called_once_with(self.clip)
        self.assertEqual(self.review.text, self.voice["stt"]["transcript"])
        self.assertEqual(self.messages(), self.voice["stt"]["expectedMessages"]["preview"])
        self.review.edit(self.voice["stt"]["editedTranscript"])
        self.assertEqual(self.review.text, self.voice["stt"]["editedTranscript"])
        self.assertEqual(self.messages(), self.voice["stt"]["expectedMessages"]["edit"])

    async def test_review_02_discard_clip_before_upload_and_discard_transcript(self) -> None:
        self.review.stage_clip(self.clip)
        self.review.discard()
        self.assertIsNone(await self.review.transcribe())
        self.stt.assert_not_called()

        await self.preview()
        self.review.edit(self.voice["stt"]["editedTranscript"])
        self.review.discard()
        self.assertEqual(self.review.text, "")
        self.assertFalse(await self.review.send())
        self.assertEqual(self.messages(), self.voice["stt"]["expectedMessages"]["discard"])

    async def test_review_02_ignores_stt_after_discard_replace_or_manual_input(self) -> None:
        for action in ("discard", "replace", "type"):
            with self.subTest(action=action):
                started = asyncio.Event()
                complete = asyncio.get_running_loop().create_future()

                async def delayed_stt(_: bytes) -> Transcription:
                    started.set()
                    return await complete

                review = VoiceReview(delayed_stt, self.chat)
                review.stage_clip(self.clip)
                task = asyncio.create_task(review.transcribe())
                await started.wait()
                if action == "replace":
                    review.stage_clip(self.limit)
                elif action == "type":
                    review.edit("Nhập bằng chữ")
                else:
                    review.discard()
                complete.set_result(Transcription(self.voice["stt"]["transcript"], 1000))
                self.assertIsNone(await task)
                self.assertEqual(review.text, "Nhập bằng chữ" if action == "type" else "")
        self.chat.assert_not_awaited()

    async def test_review_03_only_explicit_trimmed_send_and_no_duplicate_in_flight(self) -> None:
        self.review.edit(" \t\n ")
        self.assertFalse(await self.review.send())
        self.chat.assert_not_awaited()
        await self.preview()
        edited = self.voice["stt"]["editedTranscript"]
        self.review.edit(f"  {edited}  ")

        started, complete = asyncio.Event(), asyncio.Event()

        async def delayed_chat(_: str) -> None:
            started.set()
            await complete.wait()

        self.chat.side_effect = delayed_chat
        task = asyncio.create_task(self.review.send())
        await started.wait()
        self.assertFalse(await self.review.send())
        complete.set()
        self.assertTrue(await task)
        self.assertFalse(await self.review.send())
        self.assertEqual(self.messages(), self.voice["stt"]["expectedMessages"]["explicitSendAfterEdit"])

    async def test_failed_chat_keeps_text_without_auto_retry(self) -> None:
        self.review.edit("Chuyển cho An 50 nghìn")
        self.chat.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            await self.review.send()
        self.chat.assert_awaited_once_with("Chuyển cho An 50 nghìn")
        self.assertEqual(self.review.text, "Chuyển cho An 50 nghìn")

    async def test_stt_01_invalid_container_and_limit_are_checked_before_provider(self) -> None:
        for clip, code in (
            (b"not a WebM file", "AUDIO_INVALID"), (self.matroska, "AUDIO_INVALID"),
            (self.vorbis, "UNSUPPORTED_MEDIA_TYPE"),
            (b"0" * (MAX_CLIP_BYTES + 1), "PAYLOAD_TOO_LARGE"), (self.long, "AUDIO_TOO_LONG"),
        ):
            with self.subTest(code=code):
                self.review.stage_clip(clip)
                with self.assertRaisesRegex(VoiceError, f"^{code}$"):
                    await self.review.transcribe()
                self.assertEqual(self.review.text, "")
        self.stt.assert_not_called()
        self.chat.assert_not_awaited()
        self.assertEqual(measure_webm_opus(self.limit), 30_000)

        probed_paths = []

        def timed_out(command: list[str], **_: object) -> None:
            path = Path(command[-1])
            self.assertTrue(path.is_file())
            probed_paths.append(path)
            raise subprocess.TimeoutExpired("ffprobe", 5)

        with patch("m0_voice.subprocess.run", side_effect=timed_out):
            with self.assertRaisesRegex(VoiceError, "^AUDIO_INVALID$"):
                transcribe_clip(self.clip, self.stt)
        self.assertEqual(len(probed_paths), 1)
        self.assertFalse(probed_paths[0].exists())
        self.stt.assert_not_called()

    async def test_stt_01_timeout_or_empty_transcript_can_fall_back_to_text(self) -> None:
        for code in ("PROVIDER_TIMEOUT", "TRANSCRIPT_EMPTY"):
            with self.subTest(code=code):
                self.stt.reset_mock()
                self.chat.reset_mock()
                self.stt.return_value = "  "
                self.stt.side_effect = VoiceError(code) if code == "PROVIDER_TIMEOUT" else None
                self.review.stage_clip(self.clip)
                with self.assertRaisesRegex(VoiceError, f"^{code}$"):
                    await self.review.transcribe()
                self.stt.assert_called_once_with(self.clip)
                self.chat.assert_not_awaited()
                self.assertEqual(self.review.text, "")
                text = self.voice["stt"]["editedTranscript"]
                self.review.edit(text)
                self.assertTrue(await self.review.send())
                self.chat.assert_awaited_once_with(text)

    async def test_tts_01_uses_stored_text_and_denies_stale_and_cross_session(self) -> None:
        session_a, session_b = AuthenticatedSession(), AuthenticatedSession()
        samples = self.voice["tts"]["samples"]
        sources = {session_a: {
            **{str(sample["amountVnd"]): SpeechSource(sample["text"]) for sample in samples},
            "stale": SpeechSource(samples[0]["text"], current=False),
            "literal": SpeechSource("An & Bình <break/>"),
        }}
        tts = Mock(return_value=b"mock mp3")
        namespace = "{http://www.w3.org/2001/10/synthesis}"
        for sample in samples:
            self.assertEqual(synthesize_response(sources, session_a, str(sample["amountVnd"]), tts), b"mock mp3")
            voice = ElementTree.fromstring(tts.call_args.args[0]).find(namespace + "voice")
            self.assertEqual(voice.attrib, {"name": VIETNAMESE_VOICE})
            self.assertEqual(voice.text, sample["text"])
        synthesize_response(sources, session_a, "literal", tts)
        voice = ElementTree.fromstring(tts.call_args.args[0]).find(namespace + "voice")
        self.assertEqual(voice.text, "An & Bình <break/>")
        self.assertEqual(list(voice), [])
        tts.reset_mock()
        for session, response_id, code in (
            (session_a, "unknown", "RESOURCE_NOT_FOUND"), (session_b, "15000", "RESOURCE_NOT_FOUND"),
            (session_a, "stale", "SPEECH_SOURCE_STALE"),
        ):
            with self.subTest(code=code):
                with self.assertRaisesRegex(VoiceError, f"^{code}$"):
                    synthesize_response(sources, session, response_id, tts)
        tts.assert_not_called()
        self.chat.assert_not_awaited()

    async def test_fallback_01_tts_failure_leaves_text_and_does_not_repeat_chat(self) -> None:
        session = AuthenticatedSession()
        sample = self.voice["tts"]["samples"][0]
        stored = SpeechSource(sample["text"])
        sources = {session: {"response": stored}}
        self.review.edit(self.voice["stt"]["editedTranscript"])
        self.assertTrue(await self.review.send())
        tts = Mock(side_effect=VoiceError("PROVIDER_UNAVAILABLE"))
        with self.assertRaisesRegex(VoiceError, "^PROVIDER_UNAVAILABLE$"):
            synthesize_response(sources, session, "response", tts)
        self.assertEqual(sources[session]["response"].text, sample["text"])
        tts.assert_called_once()
        self.chat.assert_awaited_once()
        self.stt.assert_not_called()

    async def test_fallback_01_simulated_microphone_denial_allows_typed_text(self) -> None:
        capture = Mock(side_effect=PermissionError)
        with self.assertRaises(PermissionError):
            self.review.stage_clip(capture())
        self.assertIsNone(await self.review.transcribe())
        text = self.voice["stt"]["editedTranscript"]
        self.review.edit(text)
        self.assertTrue(await self.review.send())
        self.stt.assert_not_called()
        self.chat.assert_awaited_once_with(text)


class VoiceAdapterTests(unittest.TestCase):
    @patch("voice_providers.http.client.HTTPSConnection")
    def test_gemini_sends_only_inline_audio_with_generic_instruction_and_parses_text(self, connection: Mock) -> None:
        wire = connection.return_value
        response = wire.getresponse.return_value
        response.status = 200
        response.getheader.return_value = "application/json"
        response.read.return_value = json.dumps({"candidates": [{
            "finishReason": "STOP", "content": {"parts": [
                {"thought": True, "text": "not a transcript"}, {"text": '{"transcript":"An"}'},
            ]},
        }]}).encode()
        provider = GeminiTranscriber("test-key", "gemini-4-hydrogen")
        self.assertEqual(provider(b"webm"), "An")
        method, path, body, headers = wire.request.call_args.args
        self.assertEqual((method, path), ("POST", "/v1beta/models/gemini-4-hydrogen:generateContent"))
        request = json.loads(body)
        self.assertEqual(request["contents"], [{"role": "user", "parts": [
            {"inlineData": {"mimeType": "audio/webm", "data": "d2VibQ=="}},
        ]}])
        self.assertNotIn("Chuyển cho An".encode(), body)
        self.assertNotIn(b"50000", body)
        self.assertEqual(headers["Content-Type"], "application/json")
        response.read.return_value = b'{"candidates":[{"finishReason":"MAX_TOKENS"}]}'
        with self.assertRaisesRegex(VoiceError, "^PROVIDER_UNAVAILABLE$"):
            provider(b"webm")

    @patch("voice_providers.http.client.HTTPSConnection")
    def test_openai_posts_only_model_and_clip_without_prompt(self, connection: Mock) -> None:
        wire = connection.return_value
        wire.getresponse.return_value = Mock(status=200, read=Mock(return_value=b'{"text":"An"}'))
        wire.getresponse.return_value.getheader.return_value = "application/json"
        self.assertEqual(OpenAITranscriber("test-key")(b"webm-content"), "An")
        connection.assert_called_once_with("api.openai.com", timeout=15)
        method, path, body, headers = wire.request.call_args.args
        self.assertEqual((method, path), ("POST", "/v1/audio/transcriptions"))
        self.assertIn(STT_MODEL.encode(), body)
        self.assertIn(b'name="file"; filename="clip.webm"', body)
        self.assertIn(b"\r\n\r\nwebm-content\r\n", body)
        self.assertEqual(body.count(b"Content-Disposition:"), 2)
        self.assertTrue(headers["Content-Type"].startswith("multipart/form-data; boundary="))
        wire.close.assert_called_once()

    @patch("voice_providers.http.client.HTTPSConnection")
    def test_azure_posts_ssml_and_does_not_expose_upstream_error_body(self, connection: Mock) -> None:
        wire = connection.return_value
        response = wire.getresponse.return_value
        response.status = 429
        provider = AzureSynthesizer("test-key", "japaneast")
        with self.assertRaisesRegex(VoiceError, r"^RATE_LIMITED \(HTTP 429\)$"):
            provider("<speak/>")
        connection.assert_called_once_with("japaneast.tts.speech.microsoft.com", timeout=15)
        method, path, body, headers = wire.request.call_args.args
        self.assertEqual((method, path, body), ("POST", "/cognitiveservices/v1", b"<speak/>"))
        self.assertEqual(headers["X-Microsoft-OutputFormat"], AZURE_MP3_FORMAT)
        response.read.assert_not_called()
        wire.request.assert_called_once()
        wire.close.assert_called_once()
