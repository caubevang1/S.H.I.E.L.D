import json

import pytest
from app.modules.agent.prompts import CINEMA_PLAN_PROMPT, INTENT_PROMPT, STT_PROMPT
from app.modules.agent.providers.mock import MockLLMAdapter
from app.modules.agent.schemas import (
    InvalidProposalError,
    validate_agent_proposal_json,
    validate_cart_selection_json,
)


def test_strict_transfer_proposal_and_duplicate_key_rejection() -> None:
    valid = json.dumps({
        "intent": "TRANSFER",
        "status": "READY_FOR_DRAFT",
        "slots": {"recipientName": "Mẹ", "amountVnd": 500_000, "note": "Tiền sinh hoạt"},
        "missingFields": [],
        "clarifyingQuestion": None,
    })
    parsed = validate_agent_proposal_json(valid)
    assert parsed.intent == "TRANSFER"
    assert parsed.slots.amountVnd == 500_000

    # Duplicate JSON key must be rejected
    dup_raw = '{"intent":"TRANSFER","intent":"UNKNOWN"}'
    with pytest.raises(InvalidProposalError):
        validate_agent_proposal_json(dup_raw)

    # Extra unknown field must be rejected
    with pytest.raises(InvalidProposalError):
        validate_agent_proposal_json(
            json.dumps({
                "intent": "TRANSFER",
                "status": "READY_FOR_DRAFT",
                "slots": {"recipientName": "An", "amountVnd": 50000, "walletId": "forbidden"},
                "missingFields": [],
                "clarifyingQuestion": None,
            })
        )

    # Boolean / string coercion for amountVnd must be rejected
    with pytest.raises(InvalidProposalError):
        validate_agent_proposal_json(
            json.dumps({
                "intent": "TRANSFER",
                "status": "READY_FOR_DRAFT",
                "slots": {"recipientName": "An", "amountVnd": True},
                "missingFields": [],
                "clarifyingQuestion": None,
            })
        )


def test_pay_bill_forbids_llm_amount_and_supports_all_six_intents() -> None:
    # PAY_BILL must forbid LLM injecting amountVnd
    with pytest.raises(InvalidProposalError):
        validate_agent_proposal_json(
            json.dumps({
                "intent": "PAY_BILL",
                "status": "READY_FOR_DRAFT",
                "slots": {"billType": "ELECTRICITY", "periodKey": "CURRENT", "amountVnd": 1},
                "missingFields": [],
                "clarifyingQuestion": None,
            })
        )

    valid_bill = validate_agent_proposal_json(
        json.dumps({
            "intent": "PAY_BILL",
            "status": "READY_FOR_DRAFT",
            "slots": {"billType": "ELECTRICITY", "periodKey": "CURRENT"},
            "missingFields": [],
            "clarifyingQuestion": None,
        })
    )
    assert valid_bill.intent == "PAY_BILL"

    valid_cinema = validate_agent_proposal_json(
        json.dumps({
            "intent": "CINEMA_CHECKOUT",
            "status": "READY_FOR_DRAFT",
            "slots": {"ticketCount": 2, "includeCombo": True, "maxBudgetVnd": 400_000},
            "missingFields": [],
            "clarifyingQuestion": None,
        })
    )
    assert valid_cinema.intent == "CINEMA_CHECKOUT"

    valid_query = validate_agent_proposal_json(
        json.dumps({
            "intent": "QUERY",
            "status": "ANSWER_ONLY",
            "slots": {"queryType": "WALLET_BALANCE"},
            "missingFields": [],
            "clarifyingQuestion": None,
        })
    )
    assert valid_query.intent == "QUERY"

    valid_cancel = validate_agent_proposal_json(
        json.dumps({
            "intent": "CANCEL",
            "status": "ANSWER_ONLY",
            "slots": {"targetAction": "CANCEL_DRAFT"},
            "missingFields": [],
            "clarifyingQuestion": None,
        })
    )
    assert valid_cancel.intent == "CANCEL"

    valid_unknown = validate_agent_proposal_json(
        json.dumps({
            "intent": "UNKNOWN",
            "status": "UNSUPPORTED",
            "slots": {},
            "missingFields": [],
            "clarifyingQuestion": None,
        })
    )
    assert valid_unknown.intent == "UNKNOWN"


def test_cart_selection_proposal_and_prompt_hashes() -> None:
    cart = validate_cart_selection_json(
        json.dumps({
            "status": "CANDIDATE_CART",
            "merchantId": "99999999-9999-4999-8999-999999999999",
            "items": [{"itemId": "88888888-8888-4888-8888-888888888881", "quantity": 2}],
            "rationaleVi": "2 vé tiêu chuẩn tổng 180.000 đ.",
            "clarifyingQuestion": None,
        })
    )
    assert cart.status == "CANDIDATE_CART"
    assert len(INTENT_PROMPT.sha256) == 64
    assert len(CINEMA_PLAN_PROMPT.sha256) == 64
    assert len(STT_PROMPT.sha256) == 64


async def test_mock_llm_adapter_offline_deterministic() -> None:
    adapter = MockLLMAdapter()
    raw = await adapter.generate_structured(
        system_prompt=INTENT_PROMPT.text,
        user_payload="Chuyển cho mẹ 500 nghìn",
        json_schema={},
        max_output_tokens=512,
        timeout_seconds=5.0,
    )
    parsed = validate_agent_proposal_json(raw)
    assert parsed.intent == "TRANSFER"
    assert parsed.status == "READY_FOR_DRAFT"
    assert parsed.slots.amountVnd == 500_000

    ambig_raw = await adapter.generate_structured(
        system_prompt=INTENT_PROMPT.text,
        user_payload="Chuyển cho An năm mươi",
        json_schema={},
        max_output_tokens=512,
        timeout_seconds=5.0,
    )
    ambig = validate_agent_proposal_json(ambig_raw)
    assert ambig.status == "NEED_CLARIFICATION"
