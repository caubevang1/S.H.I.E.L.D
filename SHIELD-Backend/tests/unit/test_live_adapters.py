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


async def test_live_adapters_single_semaphore_concurrency_timeout_and_permit_release() -> None:
    """R1-03: Shared adapter semaphore enforces concurrency, timeout, and permit release."""
    for limit in (1, 2):
        sem = asyncio.Semaphore(limit)
        active = 0
        max_active = 0

        async def _async_handler(request: httpx.Request) -> httpx.Response:
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            try:
                await asyncio.sleep(0.08)
                if "speech.microsoft.com" in str(request.url):
                    return httpx.Response(
                        200,
                        headers={"Content-Type": "audio/mpeg"},
                        content=b"ID3" + b"\x00" * 32,
                    )
                if b"inlineData" in request.content:
                    payload: dict[str, object] = {"transcript": "Chuyển cho mẹ 500 nghìn"}
                else:
                    payload = {
                        "intent": "QUERY",
                        "status": "ANSWER_ONLY",
                        "slots": {"queryType": "WALLET_BALANCE"},
                        "missingFields": [],
                        "clarifyingQuestion": None,
                    }
                return httpx.Response(
                    200,
                    json={
                        "candidates": [
                            {
                                "finishReason": "STOP",
                                "content": {"parts": [{"text": json.dumps(payload)}]},
                            }
                        ]
                    },
                )
            finally:
                active -= 1

        async with httpx.AsyncClient(transport=httpx.MockTransport(_async_handler)) as client:
            llm = GeminiAsyncAdapter(
                model_id="gemini-3.5-flash-lite",
                api_key="test-key",
                client=client,
                semaphore=sem,
            )
            stt = GeminiSTTAdapter(
                model_id="gemini-4-hydrogen",
                api_key="test-key",
                client=client,
                semaphore=sem,
            )
            tts = AzureTTSAdapter(
                api_key="test-az",
                region="japaneast",
                client=client,
                semaphore=sem,
            )
            results = await asyncio.gather(
                llm.generate_structured(
                    system_prompt="s",
                    user_payload="u",
                    json_schema={},
                    max_output_tokens=128,
                    timeout_seconds=2.0,
                ),
                stt.transcribe_webm_opus(clip_bytes=b"w", timeout_seconds=2.0),
                tts.synthesize_mp3(ssml_payload="<speak/>", timeout_seconds=2.0),
            )
            assert len(results) == 3
            assert max_active <= limit
            assert sem._value == limit

            # Verify queued wait timeout releases/preserves permits and returns contract error
            if limit == 1:
                slow_task = asyncio.create_task(
                    stt.transcribe_webm_opus(clip_bytes=b"slow", timeout_seconds=1.0)
                )
                await asyncio.sleep(0.01)
                with pytest.raises(TrustPayError) as exc_info:
                    await tts.synthesize_mp3(ssml_payload="<speak/>", timeout_seconds=0.02)
                assert exc_info.value.code == "PROVIDER_TIMEOUT"
                await slow_task
                assert sem._value == 1

                # Verify task cancellation while holding permit releases it cleanly
                cancel_task = asyncio.create_task(
                    llm.generate_structured(
                        system_prompt="s",
                        user_payload="u",
                        json_schema={},
                        max_output_tokens=128,
                        timeout_seconds=2.0,
                    )
                )
                await asyncio.sleep(0.01)
                cancel_task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await cancel_task
                assert sem._value == 1
