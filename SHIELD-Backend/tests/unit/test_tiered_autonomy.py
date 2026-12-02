"""Tiered Autonomy (30/11/2026): Tier-1 read-only analysis loop + standing mandate checks.

Covers VT-LOOP-01 (grounding, allowlist, bounds) and the pure parts of VT-AUTO-0x.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

import pytest
from app.core.errors import ShieldError
from app.modules.agent.graph import build_agent_graph
from app.modules.agent.grounding import GroundingError, render_grounded_answer, resolve_ref
from app.modules.agent.nodes import TurnInput
from app.modules.agent.providers.mock import MockLLMAdapter
from app.modules.agent.schemas import (
    AnalysisAnswer,
    InvalidProposalError,
    validate_agent_proposal_json,
    validate_analysis_step_json,
)
from app.modules.agentshield.ports import AuthenticatedContext
from app.modules.agentshield.standing_mandate import (
    autopay_execution_key_digest,
    compute_standing_mandate_mac,
    evaluate_standing_mandate,
)

SIGNING_KEY = "test-signing-key-at-least-32-bytes-long!!"
EVN_ID = UUID("33333333-3333-4333-8333-333333333331")
BILL_ID = UUID("33333333-3333-4333-8333-333333333332")
WALLET_ID = "99999999-9999-4999-8999-999999999999"


class _ReadGateway:
    """In-memory gateway; records every call so tests can prove what the loop touched."""

    def __init__(self, *, paid: int = 500_000) -> None:
        self.calls: list[str] = []
        self.paid = paid
        self.drafts_created: list[dict[str, object]] = []

    async def find_contacts(
        self, context: AuthenticatedContext, *, query: str
    ) -> list[dict[str, str]]:
        self.calls.append("find_contacts")
        return []

    async def get_wallet_summary(self, context: AuthenticatedContext) -> dict[str, object]:
        self.calls.append("get_wallet_summary")
        return {"walletId": WALLET_ID, "balanceVnd": 9_500_000, "currency": "VND"}

    async def find_bills(
        self, context: AuthenticatedContext, *, bill_type: Literal["ELECTRICITY"], period_key: str
    ) -> list[dict[str, object]]:
        self.calls.append("find_bills")
        return [
            {
                "billId": str(BILL_ID),
                "merchantId": str(EVN_ID),
                "merchantName": "Điện lực Demo (EVN Mẫu)",
                "periodKey": "2026-11",
                "amountVnd": 320_000,
                "status": "UNPAID",
                "version": 1,
            }
        ]

    async def list_merchants(
        self, context: AuthenticatedContext, *, category: Literal["CINEMA", "UTILITY"]
    ) -> list[dict[str, object]]:
        self.calls.append("list_merchants")
        if category == "UTILITY":
            return [
                {
                    "merchantId": str(EVN_ID),
                    "displayName": "Điện lực Demo (EVN Mẫu)",
                    "category": "UTILITY",
                    "verified": True,
                    "fixtureCode": "utility-evn-demo",
                }
            ]
        return []

    async def get_catalog(
        self, context: AuthenticatedContext, *, merchant_id: UUID
    ) -> dict[str, object]:
        self.calls.append("get_catalog")
        raise AssertionError("analysis loop must never read L3 catalog text")

    async def quote_cart(
        self, context: AuthenticatedContext, *, merchant_id: UUID, items: list[dict[str, object]]
    ) -> dict[str, object]:
        self.calls.append("quote_cart")
        raise AssertionError("analysis loop must never quote")

    async def propose_draft(
        self,
        context: AuthenticatedContext,
        *,
        operation: Literal["TRANSFER", "PAY_BILL", "CINEMA_CHECKOUT"],
        payload: dict[str, object],
    ) -> dict[str, object]:
        self.calls.append("propose_draft")
        self.drafts_created.append(payload)
        return {
            "draftId": "44444444-4444-4444-8444-444444444444",
            "version": 1,
            "operation": operation,
            "totalVnd": 320_000,
            "expiresAt": "2026-11-30T09:10:00.000Z",
        }

    async def get_transaction_status(
        self, context: AuthenticatedContext, *, transaction_id: UUID | None = None
    ) -> dict[str, object] | None:
        self.calls.append("get_transaction_status")
        return None

    async def get_spending_summary(self, context: AuthenticatedContext) -> dict[str, object]:
        self.calls.append("get_spending_summary")
        return {
            "walletId": WALLET_ID,
            "balanceVnd": 10_000_000 - self.paid,
            "openingBalanceVnd": 10_000_000,
            "currency": "VND",
            "paidSessionVnd": self.paid,
            "currentBill": {
                "billId": str(BILL_ID),
                "merchantId": str(EVN_ID),
                "merchantName": "Điện lực Demo (EVN Mẫu)",
                "periodKey": "2026-11",
                "amountVnd": 320_000,
                "status": "UNPAID",
                "version": 1,
            },
            "previousBill": None,
            "billComparison": {
                "currentPeriodKey": "2026-11",
                "currentAmountVnd": 320_000,
                "currentStatus": "UNPAID",
                "previousPeriodKey": "2026-10",
                "previousAmountVnd": 295_000,
                "deltaVnd": 25_000,
                "deltaPercentTenths": 85,
                "deltaPercentDisplay": "+8,5%",
            },
            "recentTransactions": [
                {
                    "transactionId": str(uuid4()),
                    "operation": "TRANSFER",
                    "recipientDisplayName": "Mẹ",
                    "totalVnd": self.paid,
                    "committedAt": "2026-11-30T08:00:00.000Z",
                    "billId": None,
                    "cartId": None,
                }
            ],
            "duplicateContactNames": ["minh"],
        }

    async def list_autopay_mandates(self, context: AuthenticatedContext) -> list[dict[str, object]]:
        self.calls.append("list_autopay_mandates")
        return [
            {
                "standingMandateId": str(uuid4()),
                "merchantName": "Điện lực Demo (EVN Mẫu)",
                "billType": "ELECTRICITY",
                "maxAmountVnd": 1_000_000,
                "status": "ACTIVE",
                "expiresAt": "2026-12-30T08:00:00.000Z",
            }
        ]


class _ScriptedLLM:
    """Returns the mock intent for call #1, then the scripted analysis steps."""

    model_id = "scripted"
    provider_name = "test"

    def __init__(self, steps: list[str]) -> None:
        self._intent = MockLLMAdapter()
        self._steps = list(steps)
        self.payloads: list[str] = []

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_payload: str,
        json_schema: dict[str, object],
        max_output_tokens: int,
        timeout_seconds: float,
    ) -> str:
        self.payloads.append(user_payload)
        if "<analysis_task" not in user_payload:
            return await self._intent.generate_structured(
                system_prompt=system_prompt,
                user_payload=user_payload,
                json_schema=json_schema,
                max_output_tokens=max_output_tokens,
                timeout_seconds=timeout_seconds,
            )
        if not self._steps:
            return json.dumps({"action": "CALL_TOOLS", "calls": [{"tool": "get_wallet_summary"}]})
        return self._steps.pop(0)


def _ctx() -> AuthenticatedContext:
    return AuthenticatedContext(
        session_id=uuid4(),
        subject_id=uuid4(),
        conversation_id=uuid4(),
        correlation_id=uuid4(),
        request_deadline_monotonic=time.monotonic() + 20.0,
    )


def _turn(text: str) -> TurnInput:
    return {
        "text_redacted": text,
        "selected_contact_id": None,
        "history_window": (),
        "pending_state": None,
        "active_draft_ref": None,
    }


# ---------------------------------------------------------------- grounding


_RECORDS: dict[str, object] = {
    "get_spending_summary": {
        "paidSessionVnd": 500_000,
        "billComparison": {"deltaVnd": 25_000, "deltaPercentDisplay": "+8,5%"},
        "recentTransactions": [{"totalVnd": 500_000, "committedAt": "2026-11-30T08:00:00.000Z"}],
    }
}


def _answer(text: str, facts: list[dict[str, str]]) -> AnalysisAnswer:
    return AnalysisAnswer.model_validate({"text": text, "facts": facts})


def test_grounding_renders_backend_numbers_only() -> None:
    ans = _answer(
        "Bạn đã chi {{f1}}, điện tăng {{f2}} ({{f3}}), giao dịch ngày {{f4}}.",
        [
            {"id": "f1", "ref": "get_spending_summary.paidSessionVnd", "format": "VND"},
            {"id": "f2", "ref": "get_spending_summary.billComparison.deltaVnd", "format": "VND"},
            {
                "id": "f3",
                "ref": "get_spending_summary.billComparison.deltaPercentDisplay",
                "format": "PERCENT",
            },
            {
                "id": "f4",
                "ref": "get_spending_summary.recentTransactions[0].committedAt",
                "format": "DATE",
            },
        ],
    )
    out = render_grounded_answer(ans, _RECORDS)
    assert out == "Bạn đã chi 500.000 đ, điện tăng 25.000 đ (+8,5%), giao dịch ngày 30/11/2026."


@pytest.mark.parametrize(
    ("text", "facts"),
    [
        ("Bạn đã chi 999.999 đ.", []),  # hallucinated digits
        (
            "Bạn đã chi {{f1}} trong 3 ngày.",
            [  # digit outside placeholder
                {"id": "f1", "ref": "get_spending_summary.paidSessionVnd", "format": "VND"}
            ],
        ),
        (
            "Bạn có {{f1}}.",
            [  # tool not called this turn
                {"id": "f1", "ref": "get_wallet_summary.balanceVnd", "format": "VND"}
            ],
        ),
        (
            "Bạn có {{f1}}.",
            [  # index out of range
                {
                    "id": "f1",
                    "ref": "get_spending_summary.recentTransactions[3].totalVnd",
                    "format": "VND",
                }
            ],
        ),
        (
            "Tăng {{f1}}.",
            [  # wrong type for VND
                {
                    "id": "f1",
                    "ref": "get_spending_summary.billComparison.deltaPercentDisplay",
                    "format": "VND",
                }
            ],
        ),
        (
            "Chi {{f2}}.",
            [  # placeholder without fact
                {"id": "f1", "ref": "get_spending_summary.paidSessionVnd", "format": "VND"}
            ],
        ),
        (
            "Xem <b>{{f1}}</b>",
            [  # markup
                {"id": "f1", "ref": "get_spending_summary.paidSessionVnd", "format": "VND"}
            ],
        ),
    ],
)
def test_grounding_rejects_unprovable_answers(text: str, facts: list[dict[str, str]]) -> None:
    with pytest.raises(GroundingError):
        render_grounded_answer(_answer(text, facts), _RECORDS)


def test_grounding_counts_a_bare_list_record_but_rejects_other_formats_on_it() -> None:
    records: dict[str, object] = {
        "list_autopay_mandates": [
            {"merchantName": "Điện lực Demo", "maxAmountVnd": 1_000_000, "status": "ACTIVE"}
        ]
    }
    ok = _answer(
        "Bạn có {{f1}} ủy quyền, hạn mức {{f2}}.",
        [
            {"id": "f1", "ref": "list_autopay_mandates", "format": "COUNT"},
            {"id": "f2", "ref": "list_autopay_mandates[0].maxAmountVnd", "format": "VND"},
        ],
    )
    assert render_grounded_answer(ok, records) == "Bạn có 1 ủy quyền, hạn mức 1.000.000 đ."
    for fmt in ("VND", "TEXT", "PERCENT", "DATE"):
        with pytest.raises(GroundingError):
            render_grounded_answer(
                _answer("{{f1}}", [{"id": "f1", "ref": "list_autopay_mandates", "format": fmt}]),
                records,
            )
    with pytest.raises(GroundingError):  # COUNT of a status string is not provable
        render_grounded_answer(
            _answer(
                "{{f1}}",
                [{"id": "f1", "ref": "list_autopay_mandates[0].status", "format": "COUNT"}],
            ),
            records,
        )


def test_resolve_ref_rejects_malformed_paths() -> None:
    with pytest.raises(GroundingError):
        resolve_ref(_RECORDS, "get_spending_summary..paidSessionVnd")
    with pytest.raises(GroundingError):
        resolve_ref(_RECORDS, "get_spending_summary.paidSessionVnd.extra")


# ---------------------------------------------------------------- schemas


def test_analysis_step_schema_is_strict_and_read_only() -> None:
    ok = validate_analysis_step_json(
        json.dumps(
            {"action": "CALL_TOOLS", "calls": [{"tool": "find_bills", "period": "PREVIOUS"}]}
        )
    )
    assert ok.action == "CALL_TOOLS"
    bad_payloads = [
        {"action": "CALL_TOOLS", "calls": [{"tool": "propose_draft"}]},
        {"action": "CALL_TOOLS", "calls": [{"tool": "get_catalog"}]},
        {"action": "CALL_TOOLS", "calls": [{"tool": "find_bills"}]},
        {"action": "CALL_TOOLS", "calls": [{"tool": "get_wallet_summary", "period": "CURRENT"}]},
        {"action": "CALL_TOOLS", "calls": [{"tool": "get_wallet_summary"}] * 3},
        {"action": "CALL_TOOLS", "calls": [{"tool": "get_wallet_summary", "args": {"x": 1}}]},
        {"action": "EXECUTE", "calls": []},
        {"action": "FINISH", "answer": {"text": "ok", "facts": [], "extra": 1}},
    ]
    for payload in bad_payloads:
        with pytest.raises(InvalidProposalError):
            validate_analysis_step_json(json.dumps(payload))


def test_set_autopay_proposal_requires_explicit_integer_cap() -> None:
    ready = validate_agent_proposal_json(
        json.dumps(
            {
                "intent": "SET_AUTOPAY",
                "status": "READY_FOR_SETUP",
                "slots": {"billType": "ELECTRICITY", "maxAmountVnd": 1_000_000},
                "missingFields": [],
                "clarifyingQuestion": None,
            }
        )
    )
    assert ready.intent == "SET_AUTOPAY"
    for slots in (
        {"billType": "ELECTRICITY"},
        {"billType": "ELECTRICITY", "maxAmountVnd": "1000000"},
        {"billType": "WATER", "maxAmountVnd": 1},
    ):
        with pytest.raises(InvalidProposalError):
            validate_agent_proposal_json(
                json.dumps(
                    {
                        "intent": "SET_AUTOPAY",
                        "status": "READY_FOR_SETUP",
                        "slots": slots,
                        "missingFields": [],
                        "clarifyingQuestion": None,
                    }
                )
            )


# ---------------------------------------------------------------- analysis loop (graph)


async def test_mock_open_analysis_loop_answers_with_grounded_backend_numbers() -> None:
    gateway = _ReadGateway()
    graph = build_agent_graph(MockLLMAdapter(), gateway)
    out = await graph.ainvoke(
        _turn("Phân tích tình hình chi tiêu tháng này và tiền điện có tăng không?"),
        context=_ctx(),
    )
    res = out["result"]
    assert res.outcome == "ANSWERED"
    assert res.autonomy_tier == "READ_LOOP"
    assert "500.000 đ" in res.answer
    assert "25.000 đ" in res.answer and "+8,5%" in res.answer
    assert "9.500.000 đ" in res.answer
    assert [s["action"] for s in res.agent_steps] == ["CALL_TOOLS", "FINISH"]
    assert res.agent_steps[-1]["grounded"] is True
    assert set(gateway.calls) <= {"get_spending_summary", "list_autopay_mandates"}
    assert res.bill_comparison is not None


async def test_loop_falls_back_when_llm_invents_numbers() -> None:
    gateway = _ReadGateway()
    llm = _ScriptedLLM(
        [
            json.dumps({"action": "CALL_TOOLS", "calls": [{"tool": "get_spending_summary"}]}),
            json.dumps(
                {"action": "FINISH", "answer": {"text": "Bạn đã chi 9.999.999 đ.", "facts": []}}
            ),
        ]
    )
    out = await build_agent_graph(llm, gateway).ainvoke(
        _turn("Tổng quan tài chính của mình thế nào?"), context=_ctx()
    )
    res = out["result"]
    assert "9.999.999" not in res.answer
    assert "9.500.000 đ" in res.answer  # deterministic template from backend data
    assert res.agent_steps[-2]["grounded"] is False
    assert res.agent_steps[-1]["action"] == "DETERMINISTIC_FALLBACK"


async def test_loop_rejects_write_tools_and_never_creates_drafts() -> None:
    gateway = _ReadGateway()
    llm = _ScriptedLLM(
        [
            json.dumps({"action": "CALL_TOOLS", "calls": [{"tool": "propose_draft"}]}),
        ]
    )
    out = await build_agent_graph(llm, gateway).ainvoke(
        _turn("Tổng quan rồi trả luôn tiền điện giúp mình"), context=_ctx()
    )
    res = out["result"]
    assert res.outcome == "ANSWERED"
    assert gateway.drafts_created == []
    assert "propose_draft" not in gateway.calls and "quote_cart" not in gateway.calls
    assert res.agent_steps[0]["action"] == "INVALID_OUTPUT"


async def test_loop_is_bounded_in_llm_calls_and_tool_steps() -> None:
    gateway = _ReadGateway()
    always_more = json.dumps(
        {
            "action": "CALL_TOOLS",
            "calls": [{"tool": "get_wallet_summary"}, {"tool": "find_bills", "period": "CURRENT"}],
        }
    )
    llm = _ScriptedLLM([always_more] * 10)
    out = await build_agent_graph(llm, gateway).ainvoke(
        _turn("Phân tích giúp mình"), context=_ctx()
    )
    res = out["result"]
    assert len(llm.payloads) <= 4  # 1 intent + at most 3 analysis steps (AG-04)
    tool_steps = [s for s in res.agent_steps if s["action"] == "CALL_TOOLS"]
    assert len(tool_steps) <= 2
    assert len(gateway.calls) <= 5
    assert res.outcome == "ANSWERED"


async def test_loop_payload_carries_no_identifiers_or_untrusted_text() -> None:
    gateway = _ReadGateway()
    llm = _ScriptedLLM(
        [
            json.dumps(
                {
                    "action": "CALL_TOOLS",
                    "calls": [
                        {"tool": "get_spending_summary"},
                        {"tool": "find_bills", "period": "CURRENT"},
                    ],
                }
            ),
            json.dumps({"action": "FINISH", "answer": {"text": "Xong.", "facts": []}}),
        ]
    )
    await build_agent_graph(llm, gateway).ainvoke(_turn("Phân tích giúp mình"), context=_ctx())
    analysis_payloads = [p for p in llm.payloads if "<analysis_task" in p]
    assert len(analysis_payloads) == 2
    joined = "\n".join(analysis_payloads)
    assert WALLET_ID not in joined
    assert str(BILL_ID) not in joined
    assert str(EVN_ID) not in joined
    assert "untrusted_merchant_data" not in joined


# ---------------------------------------------------------------- autopay setup (graph)


async def test_set_autopay_proposes_terms_without_granting_anything() -> None:
    gateway = _ReadGateway()
    graph = build_agent_graph(MockLLMAdapter(), gateway)
    out = await graph.ainvoke(
        _turn("Tự trả tiền điện hàng tháng nếu không quá 1 triệu"), context=_ctx()
    )
    res = out["result"]
    assert res.outcome == "AUTOPAY_SETUP_READY"
    assert res.autopay_proposal == {
        "merchantId": str(EVN_ID),
        "merchantName": "Điện lực Demo (EVN Mẫu)",
        "billType": "ELECTRICITY",
        "maxAmountVnd": 1_000_000,
    }
    assert gateway.calls == ["list_merchants"]
    assert gateway.drafts_created == []

    over = await graph.ainvoke(
        _turn("Tự trả tiền điện hàng tháng nếu không quá 5 triệu"), context=_ctx()
    )
    assert over["result"].outcome == "DECLINED"
    assert over["result"].reason_code == "OVER_LIMIT"

    vague = await graph.ainvoke(_turn("Tự động trả tiền điện giúp mình"), context=_ctx())
    assert vague["result"].outcome == "NEEDS_CLARIFICATION"


# ---------------------------------------------------------------- standing mandate policy


def _sm_kwargs(**overrides: object) -> dict[str, object]:
    now = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)
    sid, subj, sm_id, nonce = uuid4(), uuid4(), uuid4(), uuid4()
    created, expires = now - timedelta(minutes=5), now + timedelta(hours=1)
    mac = compute_standing_mandate_mac(
        signing_key=SIGNING_KEY,
        key_id="k1",
        standing_mandate_id=sm_id,
        session_id=sid,
        subject_id=subj,
        merchant_id=EVN_ID,
        bill_type="ELECTRICITY",
        max_amount_vnd=1_000_000,
        nonce=nonce,
        created_at=created,
        expires_at=expires,
    )
    base: dict[str, object] = {
        "now": now,
        "signing_key": SIGNING_KEY,
        "expected_key_id": "k1",
        "session_id": sid,
        "session_subject_id": subj,
        "standing_mandate_id": sm_id,
        "mandate_session_id": sid,
        "mandate_subject_id": subj,
        "mandate_status": "ACTIVE",
        "mandate_operation": "PAY_BILL",
        "mandate_merchant_id": EVN_ID,
        "mandate_bill_type": "ELECTRICITY",
        "mandate_max_amount_vnd": 1_000_000,
        "mandate_key_id": "k1",
        "mandate_nonce": nonce,
        "mandate_mac": mac,
        "mandate_payload_schema_version": 1,
        "mandate_created_at": created,
        "mandate_expires_at": expires,
        "draft_operation": "PAY_BILL",
        "draft_merchant_id": EVN_ID,
        "draft_total_vnd": 320_000,
        "merchant_verified": True,
    }
    base.update(overrides)
    return base


def test_standing_mandate_policy_matrix() -> None:
    ok = evaluate_standing_mandate(**_sm_kwargs())  # type: ignore[arg-type]
    assert (ok.decision, ok.reason_code) == ("ALLOW", "ALLOWED")
    boundary = evaluate_standing_mandate(**_sm_kwargs(draft_total_vnd=1_000_000))  # type: ignore[arg-type]
    assert boundary.decision == "ALLOW"

    cases: list[tuple[dict[str, object], str]] = [
        ({"draft_total_vnd": 1_000_001}, "STANDING_MANDATE_LIMIT_EXCEEDED"),
        ({"mandate_status": "REVOKED"}, "STANDING_MANDATE_REVOKED"),
        ({"mandate_status": "EXPIRED"}, "STANDING_MANDATE_EXPIRED"),
        (
            {"now": datetime(2026, 11, 30, 11, 0, tzinfo=UTC)},
            "STANDING_MANDATE_EXPIRED",
        ),
        ({"mandate_max_amount_vnd": 5_000_000}, "STANDING_MANDATE_INVALID"),  # MAC tamper
        ({"mandate_mac": b"\x00" * 32}, "STANDING_MANDATE_INVALID"),
        ({"mandate_key_id": "k2"}, "STANDING_MANDATE_INVALID"),
        ({"session_subject_id": uuid4()}, "STANDING_MANDATE_INVALID"),
        ({"draft_operation": "TRANSFER"}, "STANDING_MANDATE_SCOPE_MISMATCH"),
        ({"draft_merchant_id": uuid4()}, "STANDING_MANDATE_SCOPE_MISMATCH"),
        ({"merchant_verified": False}, "STANDING_MANDATE_SCOPE_MISMATCH"),
    ]
    for overrides, expected in cases:
        res = evaluate_standing_mandate(**_sm_kwargs(**overrides))  # type: ignore[arg-type]
        assert (res.decision, res.reason_code) == ("BLOCK", expected), overrides


def test_autopay_execution_key_is_deterministic_per_draft_version() -> None:
    sm, draft = uuid4(), uuid4()
    k1 = autopay_execution_key_digest(standing_mandate_id=sm, draft_id=draft, draft_version=1)
    assert k1 == autopay_execution_key_digest(
        standing_mandate_id=sm, draft_id=draft, draft_version=1
    )
    assert k1 != autopay_execution_key_digest(
        standing_mandate_id=sm, draft_id=draft, draft_version=2
    )
    assert len(k1) == 32


class _QuotaExhaustedLLM(_ScriptedLLM):
    """Intent call succeeds, every analysis step hits a provider 429 (mapped to 503)."""

    async def generate_structured(self, **kwargs: object) -> str:
        payload = str(kwargs["user_payload"])
        if "<analysis_task" in payload:
            self.payloads.append(payload)
            raise ShieldError(
                status_code=503, code="PROVIDER_UNAVAILABLE", message="quota exhausted"
            )
        return await super().generate_structured(**kwargs)  # type: ignore[arg-type]


async def test_loop_degrades_to_backend_answer_when_provider_fails_mid_loop() -> None:
    gateway = _ReadGateway()
    llm = _QuotaExhaustedLLM([])
    out = await build_agent_graph(llm, gateway).ainvoke(
        _turn("Phân tích tình hình chi tiêu giúp mình"), context=_ctx()
    )
    res = out["result"]
    assert res.outcome == "ANSWERED"
    assert "9.500.000 đ" in res.answer
    actions = [s["action"] for s in res.agent_steps]
    assert actions == ["PROVIDER_ERROR", "DETERMINISTIC_FALLBACK"]
    assert gateway.drafts_created == []
