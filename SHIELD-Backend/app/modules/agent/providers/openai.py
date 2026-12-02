"""OpenAI Chat Completions adapter (GPT-6 Luna) implementing LLMProviderPort (Doc 12 §12.7.2).

Structured output uses ``response_format.json_schema`` with ``strict: true``. OpenAI strict mode
accepts a subset of JSON Schema, so the Pydantic schema is converted before sending:

* a root ``oneOf`` (tagged unions such as the intent proposal) is wrapped as
  ``{"proposal": {"anyOf": [...]}}`` because the root must be an object;
* ``oneOf`` becomes ``anyOf``, ``const`` becomes a one-value ``enum``, ``default`` is dropped;
* every property becomes required, and properties that were optional accept ``null``.

On the way back the wrapper is removed and ``null`` values of originally-optional properties are
dropped, so the backend Pydantic validators (the real trust boundary, including cross-field rules
strict mode cannot express) see exactly the shape they were written for.
"""

from __future__ import annotations

import asyncio
import copy
import json
import re
import time
from collections.abc import Mapping
from typing import Any

import httpx
from app.core.errors import ShieldError

_MODEL_ID_RE = re.compile(r"^gpt-[a-z0-9][a-z0-9.-]{0,79}$")
_REASONING_EFFORTS = frozenset({"", "none", "minimal", "low", "medium", "high"})
_MAX_RESPONSE_BYTES = 128 * 1024
_OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"
_DROPPED_SCHEMA_KEYS = frozenset({"default", "title", "description", "$schema", "$id"})
_WRAPPER_KEY = "proposal"


# --------------------------------------------------------------------------- schema conversion
def _accepts_null(node: Mapping[str, Any]) -> bool:
    if node.get("type") == "null":
        return True
    return any(
        isinstance(branch, Mapping) and branch.get("type") == "null"
        for branch in node.get("anyOf", [])
    )


def _to_strict_node(node: Any) -> Any:
    if isinstance(node, list):
        return [_to_strict_node(item) for item in node]
    if not isinstance(node, Mapping):
        return node
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key in _DROPPED_SCHEMA_KEYS:
            continue
        if key == "oneOf":
            out["anyOf"] = _to_strict_node(value)
        elif key == "const":
            out["enum"] = [value]
        elif key in ("$defs", "properties"):
            out[key] = {name: _to_strict_node(sub) for name, sub in value.items()}
        else:
            out[key] = _to_strict_node(value)
    if "properties" in out or out.get("type") == "object":
        props: dict[str, Any] = out.setdefault("properties", {})
        originally_required = set(node.get("required", []))
        for name, sub in list(props.items()):
            if name not in originally_required and not _accepts_null(sub):
                props[name] = {"anyOf": [sub, {"type": "null"}]}
        out["type"] = "object"
        out["required"] = list(props)
        out["additionalProperties"] = False
    return out


def to_openai_strict_schema(schema: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    """Return ``(strict_schema, wrapped)``; root unions are wrapped under ``proposal``."""
    converted: dict[str, Any] = _to_strict_node(copy.deepcopy(dict(schema)))
    if "anyOf" in converted and converted.get("type") != "object":
        defs = converted.pop("$defs", None)
        wrapped: dict[str, Any] = {
            "type": "object",
            "properties": {_WRAPPER_KEY: {"anyOf": converted["anyOf"]}},
            "required": [_WRAPPER_KEY],
            "additionalProperties": False,
        }
        if defs:
            wrapped["$defs"] = defs
        return wrapped, True
    return converted, False


# --------------------------------------------------------------------------- output normalisation
def _resolve(node: Any, defs: Mapping[str, Any]) -> Any:
    while isinstance(node, Mapping) and "$ref" in node:
        node = defs[str(node["$ref"]).rsplit("/", 1)[-1]]
    return node


def _branch_matches(value: Any, branch: Mapping[str, Any], defs: Mapping[str, Any]) -> bool:
    expected_type = branch.get("type")
    if isinstance(value, dict):
        props = branch.get("properties")
        if not isinstance(props, Mapping) or not set(value) <= set(props):
            return False
        for key, sub in props.items():
            sub = _resolve(sub, defs)
            if isinstance(sub, Mapping) and "const" in sub and value.get(key) != sub["const"]:
                return False
        return True
    if isinstance(value, bool):
        return expected_type == "boolean"
    if isinstance(value, int):
        return expected_type in ("integer", "number")
    if isinstance(value, str):
        return expected_type == "string"
    if isinstance(value, list):
        return expected_type == "array"
    return False


def strip_optional_nulls(value: Any, schema: Mapping[str, Any]) -> Any:
    """Drop ``null`` of originally-optional properties (branch-aware for unions)."""
    defs: Mapping[str, Any] = schema.get("$defs", {})

    def _walk(item: Any, node: Any) -> Any:
        node = _resolve(node, defs)
        if item is None or not isinstance(node, Mapping):
            return item
        for union_key in ("oneOf", "anyOf"):
            if union_key in node:
                for branch in (_resolve(b, defs) for b in node[union_key]):
                    if isinstance(branch, Mapping) and _branch_matches(item, branch, defs):
                        return _walk(item, branch)
                return item
        if isinstance(item, dict) and isinstance(node.get("properties"), Mapping):
            required = set(node.get("required", []))
            cleaned: dict[str, Any] = {}
            for key, sub_value in item.items():
                sub_node = node["properties"].get(key)
                result = _walk(sub_value, sub_node) if sub_node is not None else sub_value
                if result is None and key not in required:
                    continue
                cleaned[key] = result
            return cleaned
        if isinstance(item, list) and "items" in node:
            return [_walk(element, node["items"]) for element in item]
        return item

    return _walk(value, schema)


# --------------------------------------------------------------------------- adapter
class OpenAIAsyncAdapter:
    """Async OpenAI Chat Completions adapter implementing LLMProviderPort."""

    provider_name = "openai"

    def __init__(
        self,
        *,
        model_id: str,
        api_key: str,
        reasoning_effort: str = "none",
        client: httpx.AsyncClient | None = None,
        semaphore: asyncio.Semaphore | None = None,
    ) -> None:
        normalized_model = model_id.strip()
        if not _MODEL_ID_RE.fullmatch(normalized_model):
            raise ValueError(f"Invalid OpenAI model ID: {model_id!r}")
        if not api_key.strip():
            raise ValueError("OpenAI API key must not be empty")
        effort = reasoning_effort.strip().lower()
        if effort not in _REASONING_EFFORTS:
            raise ValueError(f"Invalid OpenAI reasoning effort: {reasoning_effort!r}")
        self.model_id = normalized_model
        self._api_key = api_key.strip()
        self._reasoning_effort = effort
        self._client = client
        self._semaphore = semaphore

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_payload: str,
        json_schema: dict[str, object],
        max_output_tokens: int,
        timeout_seconds: float,
    ) -> str:
        request_body: dict[str, Any] = {
            "model": self.model_id,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_payload},
            ],
            "max_completion_tokens": max_output_tokens,
        }
        wrapped = False
        if json_schema:
            strict_schema, wrapped = to_openai_strict_schema(json_schema)
            request_body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "shield_output", "schema": strict_schema, "strict": True},
            }
        else:
            request_body["response_format"] = {"type": "json_object"}
        if self._reasoning_effort:
            request_body["reasoning_effort"] = self._reasoning_effort
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._api_key}",
        }

        async def _call(effective_timeout: float) -> httpx.Response:
            if self._client is not None:
                return await self._client.post(
                    _OPENAI_CHAT_URL, headers=headers, json=request_body, timeout=effective_timeout
                )
            async with httpx.AsyncClient(timeout=effective_timeout) as transient_client:
                return await transient_client.post(
                    _OPENAI_CHAT_URL, headers=headers, json=request_body, timeout=effective_timeout
                )

        deadline = time.monotonic() + timeout_seconds
        try:
            async with asyncio.timeout(timeout_seconds):
                if self._semaphore is not None:
                    async with self._semaphore:
                        resp = await _call(max(0.05, deadline - time.monotonic()))
                else:
                    resp = await _call(timeout_seconds)
        except (TimeoutError, httpx.TimeoutException):
            raise TimeoutError("OpenAI request timed out") from None
        except httpx.HTTPError:
            raise ShieldError(
                status_code=503,
                code="PROVIDER_UNAVAILABLE",
                message="Không thể kết nối tới dịch vụ AI.",
            ) from None

        if resp.status_code != 200:
            raise ShieldError(
                status_code=503,
                code="PROVIDER_UNAVAILABLE",
                message="Nhà cung cấp AI tạm thời không khả dụng.",
            )
        if len(resp.content) > _MAX_RESPONSE_BYTES:
            raise ShieldError(
                status_code=503,
                code="AGENT_OUTPUT_INVALID",
                message="Phản hồi từ trợ lý AI vượt quá giới hạn an toàn.",
            )

        try:
            decoded = resp.json()
            choices = decoded["choices"]
            if not isinstance(choices, list) or len(choices) != 1:
                raise ValueError("Expected single choice")
            choice = choices[0]
            if choice.get("finish_reason") != "stop":
                raise ValueError("Non-stop finish_reason")
            message = choice["message"]
            if message.get("refusal"):
                raise ValueError("Model refusal")
            content = message["content"]
            if not isinstance(content, str) or not content:
                raise ValueError("Empty content")
            parsed = json.loads(content)
            if wrapped:
                if not isinstance(parsed, dict) or set(parsed) != {_WRAPPER_KEY}:
                    raise ValueError("Missing proposal wrapper")
                parsed = parsed[_WRAPPER_KEY]
            if json_schema:
                parsed = strip_optional_nulls(parsed, json_schema)
            output = json.dumps(parsed, ensure_ascii=False)
        except (KeyError, TypeError, ValueError, IndexError):
            raise ShieldError(
                status_code=503,
                code="AGENT_OUTPUT_INVALID",
                message="Đầu ra từ trợ lý AI không đạt chuẩn cấu trúc an toàn.",
            ) from None

        return output
