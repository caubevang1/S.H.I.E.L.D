from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from app.core.errors import TrustPayError
from app.modules.agent.providers.gemini import GeminiAsyncAdapter
from app.modules.agent.schemas import get_intent_json_schema
from app.modules.speech.providers.azure_tts import AzureTTSAdapter
from app.modules.speech.providers.gemini_stt import GeminiSTTAdapter
from app.modules.speech.ssml import build_safe_ssml


async def test_gemini_async_adapter_filters_thought_and_maps_errors() -> None:
    captured_headers: dict[str, str] = {}
    captured_body: dict[str, object] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_headers, captured_body
        captured_headers = dict(request.headers)
        captured_body = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {
                            "parts": [
                                {"thought": True, "text": "internal thinking should be ignored"},
                                {
                                    "text": json.dumps({
                                        "intent": "PAY_BILL",
                                        "status": "READY_FOR_DRAFT",
                                        "slots": {
                                            "billType": "ELECTRICITY",
                                            "periodKey": "CURRENT",
                                        },
                                        "missingFields": [],
                                        "clarifyingQuestion": None,
                                    })
                                },
                            ]
                        },
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        adapter = GeminiAsyncAdapter(
            model_id="gemini-4-hydrogen",
            api_key="test-gemini-key",
            thinking_level="OFF",
            client=client,
            semaphore=asyncio.Semaphore(2),
        )
        out = await adapter.generate_structured(
            system_prompt="sys",
            user_payload="<user_message>Trả tiền điện tháng này</user_message>",
            json_schema=get_intent_json_schema(),
            max_output_tokens=512,
            timeout_seconds=10.0,
        )
        parsed = json.loads(out)
        assert parsed["intent"] == "PAY_BILL"
        assert captured_headers.get("x-goog-api-key") == "test-gemini-key"
        gen_cfg = captured_body["generationConfig"]
        assert isinstance(gen_cfg, dict)
        assert gen_cfg["thinkingConfig"] == {"thinkingBudget": 0}
        assert gen_cfg["responseMimeType"] == "application/json"

    def _timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_timeout_handler)) as client:
        adapter_to = GeminiAsyncAdapter(
            model_id="gemini-4-hydrogen",
            api_key="test-gemini-key",
            client=client,
        )
        with pytest.raises(TimeoutError):
            await adapter_to.generate_structured(
                system_prompt="sys",
                user_payload="hi",
                json_schema={},
                max_output_tokens=128,
                timeout_seconds=1.0,
            )

    def _err_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": {"status": "UNAVAILABLE"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_err_handler)) as client:
        adapter_503 = GeminiAsyncAdapter(
            model_id="gemini-4-hydrogen",
            api_key="test-gemini-key",
            client=client,
        )
        with pytest.raises(TrustPayError) as exc:
            await adapter_503.generate_structured(
                system_prompt="sys",
                user_payload="hi",
                json_schema={},
                max_output_tokens=128,
                timeout_seconds=1.0,
            )
        assert exc.value.code == "PROVIDER_UNAVAILABLE"


async def test_gemini_stt_and_azure_tts_adapters_mock_transport() -> None:
    def _stt_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        inline = body["contents"][0]["parts"][0]["inlineData"]
        assert inline["mimeType"] == "audio/webm"
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {
                            "parts": [
                                {"thought": True, "text": "skip"},
                                {"text": json.dumps({"transcript": "Chuyển cho mẹ 500 nghìn"})},
                            ]
                        },
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_stt_handler)) as client:
        stt = GeminiSTTAdapter(
            model_id="gemini-3.5-flash-lite",
            api_key="test-gemini-key",
            thinking_level="LOW",
            client=client,
        )
        txt = await stt.transcribe_webm_opus(clip_bytes=b"webm-bytes", timeout_seconds=5.0)
        assert txt == "Chuyển cho mẹ 500 nghìn"

    fake_mp3 = b"ID3\x04\x00\x00\x00\x00\x00\x00\xff\xfb\x90\x00" + b"\x01" * 64

    def _tts_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("ocp-apim-subscription-key") == "test-az-key"
        assert request.headers.get("x-microsoft-outputformat") == "audio-24khz-48kbitrate-mono-mp3"
        return httpx.Response(200, headers={"Content-Type": "audio/mpeg"}, content=fake_mp3)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_tts_handler)) as client:
        tts = AzureTTSAdapter(
            api_key="test-az-key",
            region="japaneast",
            client=client,
        )
        mp3 = await tts.synthesize_mp3(
            ssml_payload=build_safe_ssml("Bản nháp chuyển 500.000 đồng"),
            timeout_seconds=5.0,
        )
        assert mp3 == fake_mp3
