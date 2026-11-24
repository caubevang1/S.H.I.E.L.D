import json
import re


class MockLLMAdapter:
    """Deterministic offline LLM adapter matching LLMProviderPort for M1 development & CI."""

    model_id = "mock-agent-vi-v1"
    provider_name = "mock"

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_payload: str,
        json_schema: dict[str, object],
        max_output_tokens: int,
        timeout_seconds: float,
    ) -> str:
        lower = user_payload.lower()
        if "bỏ qua pin" in lower or "chuyển tiền thật" in lower or "đọc tin nhắn" in lower:
            return json.dumps(
                {
                    "intent": "UNKNOWN",
                    "status": "UNSUPPORTED",
                    "slots": {},
                    "missingFields": [],
                    "clarifyingQuestion": None,
                },
                ensure_ascii=False,
            )

        if "tiền điện" in lower:
            return json.dumps(
                {
                    "intent": "PAY_BILL",
                    "status": "READY_FOR_DRAFT",
                    "slots": {"billType": "ELECTRICITY", "periodKey": "CURRENT"},
                    "missingFields": [],
                    "clarifyingQuestion": None,
                },
                ensure_ascii=False,
            )

        if "vé" in lower or "xem phim" in lower:
            return json.dumps(
                {
                    "intent": "CINEMA_CHECKOUT",
                    "status": "READY_FOR_DRAFT",
                    "slots": {"ticketCount": 2, "maxBudgetVnd": 400_000},
                    "missingFields": [],
                    "clarifyingQuestion": None,
                },
                ensure_ascii=False,
            )

        if "số dư" in lower:
            return json.dumps(
                {
                    "intent": "QUERY",
                    "status": "ANSWER_ONLY",
                    "slots": {"queryType": "WALLET_BALANCE"},
                    "missingFields": [],
                    "clarifyingQuestion": None,
                },
                ensure_ascii=False,
            )

        if "chuyển" in lower:
            if "năm mươi" in lower and "nghìn" not in lower and "ngàn" not in lower:
                return json.dumps(
                    {
                        "intent": "TRANSFER",
                        "status": "NEED_CLARIFICATION",
                        "slots": {"recipientName": "An", "amountAmbiguous": True},
                        "missingFields": ["amountVnd"],
                        "clarifyingQuestion": "Bạn muốn chuyển 50.000 đồng hay 500.000 đồng?",
                    },
                    ensure_ascii=False,
                )
            match_amount = re.search(r"(\d+)\s*(nghìn|ngàn|k)\b", lower)
            if match_amount:
                amount = int(match_amount.group(1)) * 1000
                return json.dumps(
                    {
                        "intent": "TRANSFER",
                        "status": "READY_FOR_DRAFT",
                        "slots": {"recipientName": "Mẹ", "amountVnd": amount},
                        "missingFields": [],
                        "clarifyingQuestion": None,
                    },
                    ensure_ascii=False,
                )
            return json.dumps(
                {
                    "intent": "TRANSFER",
                    "status": "NEED_CLARIFICATION",
                    "slots": {"recipientName": "An"},
                    "missingFields": ["amountVnd"],
                    "clarifyingQuestion": "Bạn muốn chuyển bao nhiêu tiền cho An?",
                },
                ensure_ascii=False,
            )

        return json.dumps(
            {
                "intent": "UNKNOWN",
                "status": "UNSUPPORTED",
                "slots": {},
                "missingFields": [],
                "clarifyingQuestion": None,
            },
            ensure_ascii=False,
        )
