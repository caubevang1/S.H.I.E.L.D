from __future__ import annotations

import json

import pytest
from app.modules.agent.providers.mock import MockLLMAdapter
from app.modules.agent.schemas import (
    InvalidProposalError,
    validate_agent_proposal_json,
)
from app.modules.agent.steward import (
    format_steward_answer,
    reconcile_and_compute_spending_plan,
)
from app.modules.agentshield.risk import detect_draft_risk_signals, detect_turn_risk_signals
from app.modules.transaction.draft_service import compute_plan_impact


def _sample_summary(
    *,
    balance_vnd: int = 3_200_000,
    bill_status: str = "UNPAID",
    recent_transactions: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "walletId": "11111111-1111-4111-8111-111111111111",
        "balanceVnd": balance_vnd,
        "openingBalanceVnd": 3_200_000,
        "currency": "VND",
        "paidSessionVnd": 3_200_000 - balance_vnd,
        "currentBill": {
            "billId": "33333333-3333-4333-8333-333333333332",
            "merchantId": "33333333-3333-4333-8333-333333333331",
            "merchantName": "Điện lực Demo (EVN Mẫu)",
            "periodKey": "2026-11",
            "amountVnd": 320_000,
            "status": bill_status,
            "version": 1 if bill_status == "UNPAID" else 2,
        },
        "previousBill": {
            "billId": "33333333-3333-4333-8333-333333333333",
            "merchantId": "33333333-3333-4333-8333-333333333331",
            "merchantName": "Điện lực Demo (EVN Mẫu)",
            "periodKey": "2026-10",
            "amountVnd": 295_000,
            "status": "PAID",
            "version": 1,
        },
        "billComparison": {
            "currentPeriodKey": "2026-11",
            "currentAmountVnd": 320_000,
            "currentStatus": bill_status,
            "previousPeriodKey": "2026-10",
            "previousAmountVnd": 295_000,
            "deltaVnd": 25_000,
            "deltaPercentTenths": 85,
            "deltaPercentDisplay": "+8,5%",
        },
        "recentTransactions": recent_transactions or [],
        "duplicateContactNames": ["minh"],
    }


def test_spending_plan_strict_schema_and_exact_vnd_chain() -> None:
    # 1. Strict schema rejects extra fields and float/bool coercion
    with pytest.raises(InvalidProposalError):
        validate_agent_proposal_json(
            json.dumps({
                "intent": "SPENDING_PLAN",
                "status": "PLAN_ONLY",
                "slots": {"reservedVnd": True, "immediateAction": "NONE"},
                "missingFields": [],
                "clarifyingQuestion": None,
            })
        )

    # 2. Exact Act 1 arithmetic chain: 3.2M -> 2.5M reserve -> 820k planned (shortfall 120k)
    p1 = reconcile_and_compute_spending_plan(
        existing_plan=None,
        update_slots={
            "reservedVnd": 2_500_000,
            "reservedLabel": "Tiền nhà",
            "includeElectricityBill": True,
            "plannedTransfers": [{"recipientName": "Mẹ", "amountVnd": 500_000}],
        },
        spending_summary=_sample_summary(),
        now_iso="2026-11-26T08:00:00.000Z",
    )
    assert p1["balanceVnd"] == 3_200_000
    assert p1["reservedVnd"] == 2_500_000
    assert p1["availableNowVnd"] == 700_000
    assert p1["plannedUnpaidVnd"] == 820_000
    assert p1["shortfallVnd"] == 120_000
    assert p1["projectedRemainingVnd"] == 0
    assert p1["reserveExceedsBalance"] is False
    assert any("380.000" in s for s in p1["suggestions"])
    ans1 = format_steward_answer(p1)
    assert "700.000" in ans1
    assert "120.000" in ans1
    assert "+8,5%" in ans1

    # 3. Rebalance Mẹ -> 300k -> total 620k, projected remaining 80k
    p2 = reconcile_and_compute_spending_plan(
        existing_plan=p1,
        update_slots={"plannedTransfers": [{"recipientName": "Mẹ", "amountVnd": 300_000}]},
        spending_summary=_sample_summary(),
        now_iso="2026-11-26T08:01:00.000Z",
    )
    assert p2["plannedUnpaidVnd"] == 620_000
    assert p2["shortfallVnd"] == 0
    assert p2["projectedRemainingVnd"] == 80_000

    # 4. After PAY_BILL commits -> balance 2.88M, available 380k, bill PAID, remaining 80k
    p3 = reconcile_and_compute_spending_plan(
        existing_plan=p2,
        update_slots=None,
        spending_summary=_sample_summary(
            balance_vnd=2_880_000,
            bill_status="PAID",
            recent_transactions=[
                {
                    "transactionId": "99999999-9999-4999-8999-999999999991",
                    "operation": "PAY_BILL",
                    "recipientDisplayName": "Điện lực Demo (EVN Mẫu)",
                    "totalVnd": 320_000,
                    "committedAt": "2026-11-26T08:02:00.000Z",
                }
            ],
        ),
        now_iso="2026-11-26T08:02:30.000Z",
    )
    assert p3["balanceVnd"] == 2_880_000
    assert p3["paidSessionVnd"] == 320_000
    assert p3["availableNowVnd"] == 380_000
    assert p3["plannedUnpaidVnd"] == 300_000
    assert p3["projectedRemainingVnd"] == 80_000
    statuses = {i["kind"]: i["status"] for i in p3["items"]}
    assert statuses == {"PAY_BILL": "PAID", "TRANSFER": "PLANNED"}

    # 5. Plan-aware guardrail detects 120k breach when proposing 500k transfer on 2.88M
    impact_breach = compute_plan_impact(
        spending_plan=p3,
        balance_vnd=2_880_000,
        draft_total_vnd=500_000,
        effective_status="AWAITING_CONFIRMATION",
    )
    assert impact_breach is not None
    assert impact_breach["availableAfterReserveVnd"] == 380_000
    assert impact_breach["reserveBreachVnd"] == 120_000
    assert impact_breach["exceedsAvailableAfterReserve"] is True

    # 6. Reserve > balance edge case
    p_over = reconcile_and_compute_spending_plan(
        existing_plan=None,
        update_slots={"reservedVnd": 5_000_000, "reservedLabel": "Tiền nhà"},
        spending_summary=_sample_summary(balance_vnd=3_200_000),
        now_iso="2026-11-26T08:03:00.000Z",
    )
    assert p_over["reserveExceedsBalance"] is True
    assert p_over["availableNowVnd"] == 0


def test_deterministic_anti_fraud_signals_and_zero_false_positives() -> None:
    # Legitimate normal transfer (Mẹ 500k on 3.2M wallet) -> ZERO false alarms
    assert detect_turn_risk_signals("Chuyển cho mẹ 500 nghìn") == []
    assert (
        detect_draft_risk_signals(
            amount_vnd=500_000,
            balance_vnd=3_200_000,
            recipient_type="CONTACT",
            recipient_name="Mẹ",
            duplicate_normalized_names={"minh"},
            existing_signals=[],
        )
        == []
    )

    # Coercion / urgency phrase triggers URGENCY_MANIPULATION_SIGNAL
    urg = detect_turn_risk_signals("Chuyển gấp cho An 500 nghìn kẻo khóa ví ngay lập tức")
    assert [s["code"] for s in urg] == ["URGENCY_MANIPULATION_SIGNAL"]

    # Duplicate contact name + high amount near limit
    combined = detect_draft_risk_signals(
        amount_vnd=3_000_000,
        balance_vnd=3_200_000,
        recipient_type="CONTACT",
        recipient_name="Minh",
        duplicate_normalized_names={"minh"},
        existing_signals=urg,
    )
    assert {s["code"] for s in combined} == {
        "URGENCY_MANIPULATION_SIGNAL",
        "DUPLICATE_CONTACT_NAME",
        "HIGH_AMOUNT_NEAR_LIMIT",
    }


async def test_mock_adapter_steward_and_query_intents() -> None:
    adapter = MockLLMAdapter()

    raw_plan = await adapter.generate_structured(
        system_prompt="",
        user_payload=(
            "<user_message>Chừa 2 triệu rưỡi tiền nhà nhé. "
            "Trả điện tháng này xong mình gửi mẹ 500 nghìn được không?</user_message>"
        ),
        json_schema={},
        max_output_tokens=512,
        timeout_seconds=5.0,
    )
    p1 = validate_agent_proposal_json(raw_plan)
    assert p1.intent == "SPENDING_PLAN"
    assert p1.status == "PLAN_ONLY"
    assert p1.slots.reservedVnd == 2_500_000
    assert p1.slots.includeElectricityBill is True
    assert len(p1.slots.plannedTransfers) == 1
    assert p1.slots.plannedTransfers[0].recipientName == "Mẹ"
    assert p1.slots.plannedTransfers[0].amountVnd == 500_000

    raw_rebalance = await adapter.generate_structured(
        system_prompt="",
        user_payload="<user_message>Vậy gửi mẹ 300 nghìn thôi. Trả điện trước.</user_message>",
        json_schema={},
        max_output_tokens=512,
        timeout_seconds=5.0,
    )
    p2 = validate_agent_proposal_json(raw_rebalance)
    assert p2.intent == "SPENDING_PLAN"
    assert p2.status == "PLAN_AND_DRAFT"
    assert p2.slots.immediateAction == "PAY_BILL"
    assert p2.slots.plannedTransfers[0].amountVnd == 300_000

    raw_cmp = await adapter.generate_structured(
        system_prompt="",
        user_payload="<user_message>Tiền điện tháng này có tăng không?</user_message>",
        json_schema={},
        max_output_tokens=512,
        timeout_seconds=5.0,
    )
    q_cmp = validate_agent_proposal_json(raw_cmp)
    assert q_cmp.intent == "QUERY"
    assert q_cmp.slots.queryType == "BILL_COMPARISON"

    raw_act3 = await adapter.generate_structured(
        system_prompt="",
        user_payload=(
            "<user_message>Tiền điện vừa đi chưa, có cần trả lại không? "
            "Giờ mình còn bao nhiêu để chi?</user_message>"
        ),
        json_schema={},
        max_output_tokens=512,
        timeout_seconds=5.0,
    )
    q_act3 = validate_agent_proposal_json(raw_act3)
    assert q_act3.intent == "QUERY"
    assert q_act3.slots.queryType == "TRANSACTION_STATUS"
