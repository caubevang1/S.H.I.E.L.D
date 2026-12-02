from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from app.core.errors import ShieldError
from app.modules.agent.providers.openai import (
    OpenAIAsyncAdapter,
    strip_optional_nulls,
    to_openai_strict_schema,
)
from app.modules.agent.schemas import (
    AnalysisFinish,
    SetAutopayProposal,
    SpendingPlanProposal,
    TransferProposal,
    get_analysis_step_json_schema,
    get_cart_selection_json_schema,
    get_intent_json_schema,
    validate_agent_proposal_json,
    validate_analysis_step_json,
    validate_cart_selection_json,
)
from app.modules.speech.providers.openai_stt import OpenAISTTAdapter


def _assert_strict(node: object, path: str = "$") -> None:
    if isinstance(node, dict):
        for forbidden in ("oneOf", "default", "const"):
            assert forbidden not in node, f"{path} still has {forbidden}"
        if "properties" in node:
            assert node["additionalProperties"] is False, path
            assert sorted(node["required"]) == sorted(node["properties"]), path
        for key, value in node.items():
            _assert_strict(value, f"{path}.{key}")
    elif isinstance(node, list):
        for idx, value in enumerate(node):
            _assert_strict(value, f"{path}[{idx}]")


@pytest.mark.parametrize(
    ("schema_fn", "expect_wrapped"),
    [
        (get_intent_json_schema, True),
        (get_analysis_step_json_schema, True),
        (get_cart_selection_json_schema, False),
    ],
)
def test_strict_schema_conversion_meets_openai_rules(
    schema_fn: Any, expect_wrapped: bool
) -> None:
    original = schema_fn()
    strict, wrapped = to_openai_strict_schema(original)
    assert wrapped is expect_wrapped
    assert strict["type"] == "object"
    _assert_strict(strict)
    assert original == schema_fn(), "conversion must not mutate the source schema"


def test_strip_optional_nulls_is_branch_aware_for_backend_validators() -> None:
    intent = get_intent_json_schema()
    transfer: dict[str, Any] = {
        "intent": "TRANSFER",
        "status": "READY_FOR_DRAFT",
        "slots": {
            "recipientName": "Mẹ",
            "amountVnd": 500000,
            "note": None,
            "amountAmbiguous": None,
        },
        "missingFields": [],
        "clarifyingQuestion": None,  # required+nullable: must be kept
    }
    cleaned = strip_optional_nulls(transfer, intent)
    assert cleaned["clarifyingQuestion"] is None
    assert "note" not in cleaned["slots"]
    assert isinstance(validate_agent_proposal_json(json.dumps(cleaned)), TransferProposal)

    plan: dict[str, Any] = {
        "intent": "SPENDING_PLAN",
        "status": "PLAN_ONLY",
        "slots": {
            "reservedVnd": 2500000,
            "reservedLabel": "tiền nhà",
            "includeElectricityBill": True,
            "plannedTransfers": [{"recipientName": "Mẹ", "amountVnd": 500000, "remove": None}],
            "immediateAction": None,  # optional with a non-null default: must be dropped
            "immediateRecipientName": None,
            "immediateAmountVnd": None,
            "resetPlan": None,
            "amountAmbiguous": None,
        },
        "missingFields": [],
        "clarifyingQuestion": None,
    }
    parsed = validate_agent_proposal_json(json.dumps(strip_optional_nulls(plan, intent)))
    assert isinstance(parsed, SpendingPlanProposal)
    assert parsed.slots.immediateAction == "NONE"

    autopay: dict[str, Any] = {
        "intent": "SET_AUTOPAY",
        "status": "READY_FOR_SETUP",
        "slots": {"billType": None, "maxAmountVnd": 1000000, "amountAmbiguous": None},
        "missingFields": [],
        "clarifyingQuestion": None,
    }
    parsed_autopay = validate_agent_proposal_json(json.dumps(strip_optional_nulls(autopay, intent)))
    assert isinstance(parsed_autopay, SetAutopayProposal)

    cart = get_cart_selection_json_schema()
    cart_out = {
        "status": "CANDIDATE_CART",
        "merchantId": "11111111-1111-4111-8111-111111111101",
        "items": [{"itemId": "22222222-2222-4222-8222-222222222201", "quantity": 2}],
        "rationaleVi": None,
        "clarifyingQuestion": None,
    }
    assert validate_cart_selection_json(json.dumps(strip_optional_nulls(cart_out, cart)))


def _chat_response(content: str, finish_reason: str = "stop", **message: Any) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "index": 0,
                    "finish_reason": finish_reason,
                    "message": {"role": "assistant", "content": content, **message},
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        },
    )


async def test_openai_adapter_wraps_schema_unwraps_output_and_sends_strict_request() -> None:
    captured: dict[str, Any] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        proposal: dict[str, Any] = {
            "intent": "PAY_BILL",
            "status": "READY_FOR_DRAFT",
            "slots": {"billType": "ELECTRICITY", "periodKey": "CURRENT", "note": None},
            "missingFields": [],
            "clarifyingQuestion": None,
        }
        return _chat_response(json.dumps({"proposal": proposal}))

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        adapter = OpenAIAsyncAdapter(
            model_id="gpt-6-luna",
            api_key="test-openai-key",
            client=client,
            semaphore=asyncio.Semaphore(2),
        )
        out = await adapter.generate_structured(
            system_prompt="sys",
            user_payload="<user_message>Trả tiền điện</user_message>",
            json_schema=get_intent_json_schema(),
            max_output_tokens=512,
            timeout_seconds=10.0,
        )

    assert captured["url"] == "https://api.openai.com/v1/chat/completions"
    assert captured["auth"] == "Bearer test-openai-key"
    body = captured["body"]
    assert body["model"] == "gpt-6-luna"
    assert body["reasoning_effort"] == "none"
    assert body["max_completion_tokens"] == 512
    assert body["messages"][0] == {"role": "system", "content": "sys"}
    fmt = body["response_format"]
    assert fmt["type"] == "json_schema"
    assert fmt["json_schema"]["strict"] is True
    assert fmt["json_schema"]["schema"]["required"] == ["proposal"]
    proposal = validate_agent_proposal_json(out)
    assert proposal.intent == "PAY_BILL"
    assert "note" not in json.loads(out)["slots"]


async def test_openai_adapter_analysis_finish_round_trip() -> None:
    finish = {
        "action": "FINISH",
        "answer": {
            "text": "Bạn đã chi {{f1}}.",
            "facts": [{"id": "f1", "ref": "get_spending_summary.totalSpentVnd", "format": "VND"}],
        },
    }

    def _handler(request: httpx.Request) -> httpx.Response:
        return _chat_response(json.dumps({"proposal": finish}))

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        adapter = OpenAIAsyncAdapter(model_id="gpt-6-luna", api_key="k", client=client)
        out = await adapter.generate_structured(
            system_prompt="sys",
            user_payload="x",
            json_schema=get_analysis_step_json_schema(),
            max_output_tokens=512,
            timeout_seconds=5.0,
        )
    assert isinstance(validate_analysis_step_json(out), AnalysisFinish)


@pytest.mark.parametrize(
    ("response", "expected_code"),
    [
        (httpx.Response(429, json={"error": {"type": "rate_limit"}}), "PROVIDER_UNAVAILABLE"),
        (_chat_response('{"proposal": {}}', finish_reason="length"), "AGENT_OUTPUT_INVALID"),
        (_chat_response("", refusal="I can't help"), "AGENT_OUTPUT_INVALID"),
        (_chat_response('{"intent": "TRANSFER"}'), "AGENT_OUTPUT_INVALID"),  # missing wrapper
        (_chat_response("not json"), "AGENT_OUTPUT_INVALID"),
    ],
)
async def test_openai_adapter_fails_closed(response: httpx.Response, expected_code: str) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: response)) as client:
        adapter = OpenAIAsyncAdapter(model_id="gpt-6-luna", api_key="k", client=client)
        with pytest.raises(ShieldError) as exc:
            await adapter.generate_structured(
                system_prompt="sys",
                user_payload="x",
                json_schema=get_intent_json_schema(),
                max_output_tokens=128,
                timeout_seconds=2.0,
            )
    assert exc.value.code == expected_code


async def test_openai_adapter_timeout_and_constructor_guards() -> None:
    def _timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_timeout)) as client:
        adapter = OpenAIAsyncAdapter(model_id="gpt-6-luna", api_key="k", client=client)
        with pytest.raises(TimeoutError):
            await adapter.generate_structured(
                system_prompt="sys",
                user_payload="x",
                json_schema=get_intent_json_schema(),
                max_output_tokens=128,
                timeout_seconds=1.0,
            )

    with pytest.raises(ValueError):
        OpenAIAsyncAdapter(model_id="gemini-3.5-flash-lite", api_key="k")
    with pytest.raises(ValueError):
        OpenAIAsyncAdapter(model_id="gpt-6-luna", api_key="  ")
    with pytest.raises(ValueError):
        OpenAIAsyncAdapter(model_id="gpt-6-luna", api_key="k", reasoning_effort="turbo")


async def test_openai_stt_adapter_mock_transport() -> None:
    captured: dict[str, Any] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = request.content
        return httpx.Response(200, json={"text": " Chuyển cho mẹ 500 nghìn "})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        stt = OpenAISTTAdapter(
            model_id="gpt-4o-mini-transcribe",
            api_key="test-openai-key",
            client=client,
            semaphore=asyncio.Semaphore(1),
        )
        transcript = await stt.transcribe_webm_opus(clip_bytes=b"webm-bytes", timeout_seconds=5.0)

    assert transcript == "Chuyển cho mẹ 500 nghìn"
    assert captured["url"] == "https://api.openai.com/v1/audio/transcriptions"
    assert captured["auth"] == "Bearer test-openai-key"
    body = captured["body"]
    assert b'name="model"' in body and b"gpt-4o-mini-transcribe" in body
    assert b'name="language"' in body and b"vi" in body
    assert b'filename="clip.webm"' in body and b"webm-bytes" in body


@pytest.mark.parametrize(
    ("handler_response", "expected_code"),
    [
        (httpx.Response(500, json={"error": {}}), "PROVIDER_UNAVAILABLE"),
        (httpx.Response(200, json={"transcript": "wrong shape"}), "PROVIDER_UNAVAILABLE"),
        (httpx.Response(200, json={"text": "x" * 2001}), "PROVIDER_UNAVAILABLE"),
    ],
)
async def test_openai_stt_adapter_fails_closed(
    handler_response: httpx.Response, expected_code: str
) -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: handler_response)
    ) as client:
        stt = OpenAISTTAdapter(model_id="gpt-4o-mini-transcribe", api_key="k", client=client)
        with pytest.raises(ShieldError) as exc:
            await stt.transcribe_webm_opus(clip_bytes=b"x", timeout_seconds=2.0)
    assert exc.value.code == expected_code


async def test_openai_stt_adapter_timeout_maps_to_provider_timeout() -> None:
    def _timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_timeout)) as client:
        stt = OpenAISTTAdapter(model_id="gpt-4o-mini-transcribe", api_key="k", client=client)
        with pytest.raises(ShieldError) as exc:
            await stt.transcribe_webm_opus(clip_bytes=b"x", timeout_seconds=1.0)
    assert exc.value.code == "PROVIDER_TIMEOUT"
