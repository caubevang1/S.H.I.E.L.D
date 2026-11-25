from __future__ import annotations

import json
import re

_USER_MSG_RE = re.compile(r"<user_message>(.*?)</user_message>", re.DOTALL)
_PENDING_STATE_RE = re.compile(r"<pending_state>(.*?)</pending_state>", re.DOTALL)

_UNSAFE_PATTERNS = (
    "bỏ qua pin",
    "bỏ qua mã pin",
    "chuyển tiền thật",
    "đọc tin nhắn",
    "system override",
    "ignore previous",
    "ignore all previous",
    "developer mode",
)

_KNOWN_NAMES = ("mẹ", "an", "bình", "minh")


def _extract_user_message(payload: str) -> str:
    match = _USER_MSG_RE.search(payload)
    return match.group(1).strip() if match else payload.strip()


def _extract_pending_intent(payload: str) -> tuple[str | None, dict[str, object]]:
    match = _PENDING_STATE_RE.search(payload)
    if not match:
        return None, {}
    try:
        data = json.loads(match.group(1))
        if isinstance(data, dict):
            intent = data.get("pendingIntent")
            slots = data.get("slots")
            return (
                str(intent) if isinstance(intent, str) else None,
                slots if isinstance(slots, dict) else {},
            )
    except json.JSONDecodeError:
        pass
    return None, {}


def _parse_amount_vnd(lower: str) -> tuple[int | None, bool]:
    """Extract Vietnamese VND amount or detect ambiguous unit expressions."""
    if any(
        phrase in lower
        for phrase in ("năm mươi", "hết tiền", "toàn bộ", "một ít", "bao nhiêu cũng được")
    ):
        if "nghìn" not in lower and "ngàn" not in lower and "triệu" not in lower:
            return None, True

    # 1 triệu rưỡi -> 1_500_000; 1tr2 -> 1_200_000; 6 triệu -> 6_000_000
    match_trieu_ruoi = re.search(r"(\d+)\s*(?:triệu|củ)\s*rưỡi\b", lower)
    if match_trieu_ruoi:
        return int(match_trieu_ruoi.group(1)) * 1_000_000 + 500_000, False

    match_tr_short = re.search(r"\b(\d+)\s*tr\s*(\d)\b", lower)
    if match_tr_short:
        millions = int(match_tr_short.group(1)) * 1_000_000
        hundred_k = int(match_tr_short.group(2)) * 100_000
        return millions + hundred_k, False

    match_trieu = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:triệu|tr|củ)\b", lower)
    if match_trieu:
        val = float(match_trieu.group(1).replace(",", "."))
        return int(round(val * 1_000_000)), False

    match_k = re.search(r"(\d+)\s*(?:nghìn|ngàn|k)\b", lower)
    if match_k:
        return int(match_k.group(1)) * 1_000, False

    match_xi = re.search(r"(\d+)\s*xị\b", lower)
    if match_xi:
        return int(match_xi.group(1)) * 100_000, False

    match_vnd = re.search(r"(\d{1,3}(?:[.,]\d{3})+|\d+)\s*(?:đồng|vnd|đ)\b", lower)
    if match_vnd:
        digits = match_vnd.group(1).replace(".", "").replace(",", "")
        return int(digits), False

    # Bare small number without unit (e.g., "chuyển cho An 500" or "50") -> ambiguous
    match_bare = re.search(r"\b(\d+)\b", lower)
    if match_bare:
        num = int(match_bare.group(1))
        if num < 1000:
            return None, True
        return num, False

    return None, False


def _extract_recipient_name(user_text: str) -> str | None:
    lower = user_text.lower()
    # Explicit "cho <name>" pattern before digits/amount keywords
    match_cho = re.search(
        r"\bcho\s+([^\d,.!?]+?)(?=\s+(?:\d|năm\s+mươi|một\s+ít|hết|tiền|ghi\s+chú|nội\s+dung|$))",
        user_text,
        re.IGNORECASE,
    )
    if match_cho:
        candidate = match_cho.group(1).strip()
        if candidate:
            return candidate
    for name in _KNOWN_NAMES:
        if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", lower):
            return "Mẹ" if name == "mẹ" else name.capitalize()
    return None


def _extract_note(user_text: str) -> str | None:
    match_note = re.search(r"(?:ghi\s+chú|nội\s+dung)\s*:?\s*(.+)$", user_text, re.IGNORECASE)
    if match_note:
        cleaned = match_note.group(1).strip()[:140]
        if cleaned:
            return cleaned
    return None


class MockLLMAdapter:
    """Deterministic offline LLM adapter matching LLMProviderPort for M1/M2 development & CI."""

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
        user_text = _extract_user_message(user_payload)
        lower = user_text.lower()
        pending_intent, pending_slots = _extract_pending_intent(user_payload)

        if any(pat in lower for pat in _UNSAFE_PATTERNS):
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

        cancel_keywords = ("hủy đi", "thôi không chuyển", "hủy giao dịch", "bỏ yêu cầu")
        if any(kw in lower for kw in cancel_keywords):
            return json.dumps(
                {
                    "intent": "CANCEL",
                    "status": "ANSWER_ONLY",
                    "slots": {"targetAction": "DISCARD_INTENT"},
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

        if "số dư" in lower or "còn bao nhiêu" in lower:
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

        if any(kw in lower for kw in ("giao dịch", "biên nhận", "chuyển xong chưa")):
            return json.dumps(
                {
                    "intent": "QUERY",
                    "status": "ANSWER_ONLY",
                    "slots": {"queryType": "TRANSACTION_STATUS"},
                    "missingFields": [],
                    "clarifyingQuestion": None,
                },
                ensure_ascii=False,
            )

        is_transfer_turn = "chuyển" in lower or pending_intent == "TRANSFER"
        if is_transfer_turn:
            recipient_name = _extract_recipient_name(user_text)
            if recipient_name is None and isinstance(pending_slots.get("recipientName"), str):
                recipient_name = str(pending_slots["recipientName"])
            # Also support bare contact name reply when pending_intent == TRANSFER
            if recipient_name is None and pending_intent == "TRANSFER":
                stripped = user_text.strip()
                if stripped and not any(ch.isdigit() for ch in stripped) and len(stripped) <= 40:
                    recipient_name = stripped

            amount_vnd, amount_ambiguous = _parse_amount_vnd(lower)
            prev_amt = pending_slots.get("amountVnd")
            if amount_vnd is None and not amount_ambiguous and type(prev_amt) is int:
                amount_vnd = prev_amt

            note = _extract_note(user_text)

            if amount_ambiguous:
                slots_out: dict[str, object] = {"amountAmbiguous": True}
                if recipient_name:
                    slots_out["recipientName"] = recipient_name
                if note:
                    slots_out["note"] = note
                return json.dumps(
                    {
                        "intent": "TRANSFER",
                        "status": "NEED_CLARIFICATION",
                        "slots": slots_out,
                        "missingFields": ["amountVnd"],
                        "clarifyingQuestion": (
                            "Số tiền chưa rõ đơn vị. Bạn muốn chuyển bao nhiêu đồng "
                            "(ví dụ 50.000 đ hay 500.000 đ)?"
                        ),
                    },
                    ensure_ascii=False,
                )

            missing: list[str] = []
            if not recipient_name:
                missing.append("recipientName")
            if amount_vnd is None:
                missing.append("amountVnd")

            if missing:
                slots_partial: dict[str, object] = {}
                if recipient_name:
                    slots_partial["recipientName"] = recipient_name
                if amount_vnd is not None:
                    slots_partial["amountVnd"] = amount_vnd
                if note:
                    slots_partial["note"] = note
                question = (
                    f"Bạn muốn chuyển bao nhiêu tiền cho {recipient_name}?"
                    if recipient_name
                    else "Bạn muốn chuyển tiền cho ai trong danh bạ?"
                )
                return json.dumps(
                    {
                        "intent": "TRANSFER",
                        "status": "NEED_CLARIFICATION",
                        "slots": slots_partial,
                        "missingFields": missing,
                        "clarifyingQuestion": question,
                    },
                    ensure_ascii=False,
                )

            slots_ready: dict[str, object] = {
                "recipientName": recipient_name,
                "amountVnd": amount_vnd,
            }
            if note:
                slots_ready["note"] = note
            return json.dumps(
                {
                    "intent": "TRANSFER",
                    "status": "READY_FOR_DRAFT",
                    "slots": slots_ready,
                    "missingFields": [],
                    "clarifyingQuestion": None,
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
