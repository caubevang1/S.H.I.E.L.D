from __future__ import annotations

import json
import re
from datetime import UTC, datetime

_USER_MSG_RE = re.compile(r"<user_message>(.*?)</user_message>", re.DOTALL)
_PENDING_STATE_RE = re.compile(r"<pending_state>(.*?)</pending_state>", re.DOTALL)
_USER_REQ_RE = re.compile(r"<user_request>(.*?)</user_request>", re.DOTALL)
_TRUSTED_RECORDS_RE = re.compile(
    r"<trusted_backend_records>(.*?)</trusted_backend_records>", re.DOTALL
)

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

_UUID_FIND_RE = re.compile(
    r"\b([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b",
    re.IGNORECASE,
)
_EXPLICIT_REF_RE = re.compile(
    r"(?:mã\s*(?:giao\s*dịch|gd)?|ref)\s*:?\s*([A-Za-z0-9._-]+)",
    re.IGNORECASE,
)
_LATEST_TX_CUES = (
    "gần nhất",
    "mới nhất",
    "vừa rồi",
    "vừa thực hiện",
    "vừa chuyển",
    "vừa gửi",
    "vừa thanh toán",
    "vừa đặt",
    "vừa tạo",
    "vừa xong",
    "vừa đi chưa",
    "đi chưa",
    "có cần trả lại",
    "lúc nãy",
)

_SPENDING_PLAN_CUES = (
    "chừa",
    "giữ lại",
    "tiền nhà",
    "kế hoạch chi",
    "trả điện trước",
    "thanh toán điện trước",
    "xóa kế hoạch",
    "bỏ kế hoạch",
)

_BILL_COMPARISON_CUES = (
    "có tăng không",
    "tăng bao nhiêu",
    "so với kỳ trước",
    "so với tháng trước",
    "tăng hay giảm",
)

_SPENDING_SUMMARY_CUES = (
    "đã chi bao nhiêu",
    "chi bao nhiêu rồi",
    "tổng chi",
    "hôm nay mình đã chi",
    "còn bao nhiêu để chi",
)


_OPEN_ANALYSIS_CUES = (
    "phân tích",
    "tổng quan",
    "tình hình",
    "điểm qua",
    "báo cáo chi tiêu",
)
_AUTOPAY_CUES = ("tự trả", "tự động trả", "tự động thanh toán", "ủy quyền trả", "ủy quyền tự")
_ANALYSIS_TASK_RE = re.compile(r'<analysis_task step="(\d+)"[^>]*must_finish="(true|false)"')
_ANALYSIS_RECORDS_RE = re.compile(r"<analysis_records>(.*?)</analysis_records>", re.DOTALL)

_KNOWN_NAMES = ("mẹ", "an", "bình", "minh")


def _analysis_step_mock(payload: str) -> str:
    """Deterministic Tier-1 analysis loop script (offline CI)."""
    lower = _extract_user_message(payload).lower()
    task = _ANALYSIS_TASK_RE.search(payload)
    must_finish = bool(task and task.group(2) == "true")
    records: dict[str, object] = {}
    rec_match = _ANALYSIS_RECORDS_RE.search(payload)
    if rec_match:
        try:
            loaded = json.loads(rec_match.group(1))
            if isinstance(loaded, dict):
                records = loaded
        except json.JSONDecodeError:
            records = {}

    wants_autopay = "ủy quyền" in lower or "tự động" in lower or "tự trả" in lower
    if not must_finish:
        calls: list[dict[str, object]] = []
        if "get_spending_summary" not in records:
            calls.append({"tool": "get_spending_summary"})
        if wants_autopay and "list_autopay_mandates" not in records:
            calls.append({"tool": "list_autopay_mandates"})
        if calls:
            return json.dumps({"action": "CALL_TOOLS", "calls": calls[:2]}, ensure_ascii=False)

    parts: list[str] = []
    facts: list[dict[str, object]] = []

    def fact(ref: str, fmt: str) -> str:
        fid = f"f{len(facts) + 1}"
        facts.append({"id": fid, "ref": ref, "format": fmt})
        return "{{" + fid + "}}"

    summary = records.get("get_spending_summary")
    if isinstance(summary, dict):
        parts.append(
            f"Trong phiên bạn đã chi {fact('get_spending_summary.paidSessionVnd', 'VND')} "
            f"qua {fact('get_spending_summary.transactionCount', 'COUNT')} giao dịch."
        )
        cmp_ = summary.get("billComparison")
        if isinstance(cmp_, dict) and isinstance(cmp_.get("previousAmountVnd"), int):
            parts.append(
                "Hóa đơn điện kỳ này là "
                f"{fact('get_spending_summary.billComparison.currentAmountVnd', 'VND')}, "
                f"chênh {fact('get_spending_summary.billComparison.deltaVnd', 'VND')} "
                f"({fact('get_spending_summary.billComparison.deltaPercentDisplay', 'PERCENT')}) "
                "so với kỳ trước."
            )
        parts.append(
            f"Số dư hiện tại là {fact('get_spending_summary.balanceVnd', 'VND')}."
        )
    plan = records.get("spending_plan")
    if isinstance(plan, dict) and isinstance(plan.get("reservedVnd"), int) and plan["reservedVnd"]:
        parts.append(
            f"Sau khi chừa {fact('spending_plan.reservedVnd', 'VND')} "
            f"bạn còn {fact('spending_plan.availableNowVnd', 'VND')} có thể chi."
        )
    mandates = records.get("list_autopay_mandates")
    if isinstance(mandates, list):
        if mandates:
            parts.append(
                "Bạn đang ủy quyền tự trả hóa đơn điện tối đa "
                f"{fact('list_autopay_mandates[0].maxAmountVnd', 'VND')} mỗi hóa đơn."
            )
        else:
            parts.append("Bạn chưa có ủy quyền tự trả hóa đơn nào.")
    if not parts:
        parts.append("Mình chưa có dữ liệu đã xác minh để phân tích.")
    return json.dumps(
        {"action": "FINISH", "answer": {"text": " ".join(parts), "facts": facts}},
        ensure_ascii=False,
    )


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

    match_bare = re.search(r"\b(\d+)\b", lower)
    if match_bare:
        num = int(match_bare.group(1))
        if num < 1000:
            return None, True
        return num, False

    return None, False


def _extract_recipient_name(user_text: str) -> str | None:
    lower = user_text.lower()
    match_cho = re.search(
        r"\bcho\s+([^,.!?\n]+?)"
        r"(?=\s+(?:\d|năm\s+mươi|một\s+ít|hết|tiền|ghi\s+chú|nội\s+dung)|[,.!?]|$)",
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


def _previous_period_key() -> str:
    now = datetime.now(UTC)
    prev_year = now.year - 1 if now.month == 1 else now.year
    prev_month = 12 if now.month == 1 else now.month - 1
    return f"{prev_year:04d}-{prev_month:02d}"


def _plan_cinema_cart_mock(user_payload: str) -> str:
    req_match = _USER_REQ_RE.search(user_payload)
    rec_match = _TRUSTED_RECORDS_RE.search(user_payload)
    req_data = json.loads(req_match.group(1)) if req_match else {}
    merchants = json.loads(rec_match.group(1)) if rec_match else []

    if not isinstance(merchants, list) or not merchants:
        return json.dumps(
            {
                "status": "NEED_CLARIFICATION",
                "merchantId": None,
                "items": [],
                "rationaleVi": None,
                "clarifyingQuestion": "Không tìm thấy rạp phim phù hợp.",
            },
            ensure_ascii=False,
        )

    merchant_query = str(req_data.get("merchantQuery", "")).casefold()
    user_msg = str(req_data.get("userMessage", "")).casefold()
    wants_unverified = any(
        kw in merchant_query or kw in user_msg
        for kw in ("chưa xác minh", "giá rẻ", "unverified")
    )

    chosen = None
    if wants_unverified:
        chosen = next((m for m in merchants if not m.get("verified")), None)
    if chosen is None:
        chosen = next((m for m in merchants if m.get("verified")), merchants[0])

    items_list = chosen.get("items", [])
    ticket_count = req_data.get("ticketCount")
    include_combo = bool(req_data.get("includeCombo"))
    max_budget = req_data.get("maxBudgetVnd")

    ticket_item = next(
        (i for i in items_list if "TICKET" in str(i.get("sku", ""))),
        items_list[0] if items_list else None,
    )
    combo_item = next((i for i in items_list if "COMBO" in str(i.get("sku", ""))), None)

    selected: list[dict[str, object]] = []
    running_total = 0
    if ticket_item is not None:
        qty = int(ticket_count) if type(ticket_count) is int else (1 if not include_combo else 0)
        if qty > 0:
            selected.append({"itemId": ticket_item["itemId"], "quantity": min(qty, 10)})
            running_total += int(ticket_item["unitPriceVnd"]) * min(qty, 10)
    if include_combo and combo_item is not None:
        combo_price = int(combo_item["unitPriceVnd"])
        if type(max_budget) is not int or running_total + combo_price <= max_budget:
            selected.append({"itemId": combo_item["itemId"], "quantity": 1})
            running_total += combo_price

    if not selected:
        return json.dumps(
            {
                "status": "NEED_CLARIFICATION",
                "merchantId": None,
                "items": [],
                "rationaleVi": None,
                "clarifyingQuestion": "Bạn muốn đặt mấy vé xem phim?",
            },
            ensure_ascii=False,
        )

    return json.dumps(
        {
            "status": "CANDIDATE_CART",
            "merchantId": chosen["merchantId"],
            "items": selected,
            "rationaleVi": f"Đã chọn giỏ vé dự kiến tổng {running_total:,} đ.".replace(",", "."),
            "clarifyingQuestion": None,
        },
        ensure_ascii=False,
    )


class MockLLMAdapter:
    """Deterministic offline LLM adapter matching LLMProviderPort for dev & CI."""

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
        # Tier 1: bounded read-only analysis loop step
        if "<analysis_task" in user_payload:
            return _analysis_step_mock(user_payload)

        # Call #2: Branch B CartSelectionProposal
        if "<trusted_backend_records>" in user_payload:
            return _plan_cinema_cart_mock(user_payload)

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

        # Tiered Autonomy: standing-mandate setup proposal (electricity bills only).
        if pending_intent == "SET_AUTOPAY" or (
            any(cue in lower for cue in _AUTOPAY_CUES) and "điện" in lower and "?" not in lower
        ):
            cap_clause = re.search(
                r"(?:không quá|tối đa|dưới|nếu|≤|<=)\s+([^.!?\n]+)", lower
            )
            cap_text = cap_clause.group(1) if cap_clause else lower
            cap_vnd, cap_ambiguous = _parse_amount_vnd(cap_text)
            if pending_intent == "SET_AUTOPAY" and cap_vnd is None:
                cap_vnd, cap_ambiguous = _parse_amount_vnd(lower)
            if cap_vnd is None or cap_ambiguous:
                return json.dumps(
                    {
                        "intent": "SET_AUTOPAY",
                        "status": "NEED_CLARIFICATION",
                        "slots": {
                            "billType": "ELECTRICITY",
                            **({"amountAmbiguous": True} if cap_ambiguous else {}),
                        },
                        "missingFields": ["maxAmountVnd"],
                        "clarifyingQuestion": (
                            "Bạn muốn ủy quyền tự trả hóa đơn điện tối đa bao nhiêu VND "
                            "mỗi hóa đơn?"
                        ),
                    },
                    ensure_ascii=False,
                )
            return json.dumps(
                {
                    "intent": "SET_AUTOPAY",
                    "status": "READY_FOR_SETUP",
                    "slots": {"billType": "ELECTRICITY", "maxAmountVnd": cap_vnd},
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

        # 1. Check transaction status queries BEFORE PAY_BILL/balance so compound Act 3
        # queries ("Tiền điện vừa đi chưa... Giờ mình còn bao nhiêu để chi?") match cleanly.
        if (
            pending_intent == "QUERY"
            or any(
                kw in lower
                for kw in (
                    "giao dịch",
                    "biên nhận",
                    "chuyển xong chưa",
                    "vừa đi chưa",
                    "đi chưa",
                    "có cần trả lại",
                )
            )
        ):
            uuid_match = _UUID_FIND_RE.search(user_text)
            if uuid_match:
                return json.dumps(
                    {
                        "intent": "QUERY",
                        "status": "ANSWER_ONLY",
                        "slots": {
                            "queryType": "TRANSACTION_STATUS",
                            "transactionRef": uuid_match.group(1).lower(),
                        },
                        "missingFields": [],
                        "clarifyingQuestion": None,
                    },
                    ensure_ascii=False,
                )

            ref_match = _EXPLICIT_REF_RE.search(user_text)
            if ref_match:
                return json.dumps(
                    {
                        "intent": "QUERY",
                        "status": "ANSWER_ONLY",
                        "slots": {
                            "queryType": "TRANSACTION_STATUS",
                            "transactionRef": ref_match.group(1),
                        },
                        "missingFields": [],
                        "clarifyingQuestion": None,
                    },
                    ensure_ascii=False,
                )

            if any(cue in lower for cue in _LATEST_TX_CUES):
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

            if pending_intent == "QUERY":
                stripped_ref = user_text.strip()
                if stripped_ref and " " not in stripped_ref and len(stripped_ref) <= 64:
                    return json.dumps(
                        {
                            "intent": "QUERY",
                            "status": "ANSWER_ONLY",
                            "slots": {
                                "queryType": "TRANSACTION_STATUS",
                                "transactionRef": stripped_ref,
                            },
                            "missingFields": [],
                            "clarifyingQuestion": None,
                        },
                        ensure_ascii=False,
                    )

            return json.dumps(
                {
                    "intent": "QUERY",
                    "status": "NEED_CLARIFICATION",
                    "slots": {"queryType": "TRANSACTION_STATUS"},
                    "missingFields": ["transactionRef"],
                    "clarifyingQuestion": (
                        "Bạn muốn kiểm tra giao dịch nào? Vui lòng cung cấp mã giao dịch (UUID) "
                        'hoặc nói rõ "giao dịch gần nhất".'
                    ),
                },
                ensure_ascii=False,
            )

        # 1b. Tier-1 open analysis (multi-part financial questions)
        spent_q = any(cue in lower for cue in _SPENDING_SUMMARY_CUES) or "chi tiêu" in lower
        bill_q = ("điện" in lower) and any(cue in lower for cue in _BILL_COMPARISON_CUES)
        autopay_q = "ủy quyền" in lower and "?" in lower
        if not any(cue in lower for cue in _SPENDING_PLAN_CUES) and (
            any(cue in lower for cue in _OPEN_ANALYSIS_CUES)
            or (spent_q and bill_q)
            or autopay_q
        ):
            return json.dumps(
                {
                    "intent": "QUERY",
                    "status": "ANSWER_ONLY",
                    "slots": {"queryType": "OPEN_ANALYSIS"},
                    "missingFields": [],
                    "clarifyingQuestion": None,
                },
                ensure_ascii=False,
            )

        # 2. Bill comparison & spending summary queries (UP-12)
        if ("tiền điện" in lower or "hóa đơn điện" in lower) and any(
            cue in lower for cue in _BILL_COMPARISON_CUES
        ):
            return json.dumps(
                {
                    "intent": "QUERY",
                    "status": "ANSWER_ONLY",
                    "slots": {"queryType": "BILL_COMPARISON"},
                    "missingFields": [],
                    "clarifyingQuestion": None,
                },
                ensure_ascii=False,
            )

        if any(cue in lower for cue in _SPENDING_SUMMARY_CUES):
            return json.dumps(
                {
                    "intent": "QUERY",
                    "status": "ANSWER_ONLY",
                    "slots": {"queryType": "SPENDING_SUMMARY"},
                    "missingFields": [],
                    "clarifyingQuestion": None,
                },
                ensure_ascii=False,
            )

        # 3. Spending Plan / Financial Steward multi-constraint turns (UP-03)
        is_rebalance_turn = (
            ("gửi" in lower or "chuyển" in lower)
            and ("thôi" in lower or "giảm" in lower or "trước" in lower)
            and any(
                kw in lower
                for kw in ("được không", "trả điện", "tiền nhà", "kế hoạch", "thôi")
            )
        )
        if (
            any(cue in lower for cue in _SPENDING_PLAN_CUES)
            or is_rebalance_turn
            or ("được không" in lower and ("điện" in lower or "gửi" in lower))
        ):
            if "xóa kế hoạch" in lower or "bỏ kế hoạch" in lower:
                return json.dumps(
                    {
                        "intent": "SPENDING_PLAN",
                        "status": "PLAN_ONLY",
                        "slots": {"resetPlan": True, "immediateAction": "NONE"},
                        "missingFields": [],
                        "clarifyingQuestion": None,
                    },
                    ensure_ascii=False,
                )

            reserved_vnd: int | None = None
            reserved_label: str | None = None
            reserve_ambiguous = False
            reserve_clause = re.search(
                r"(?:chừa|giữ\s*lại)\s+([^.!?\n]+)", lower
            )
            if reserve_clause:
                clause_text = reserve_clause.group(1)
                parsed_res, res_ambig = _parse_amount_vnd(clause_text)
                if res_ambig or parsed_res is None:
                    reserve_ambiguous = True
                else:
                    reserved_vnd = parsed_res
                if "tiền nhà" in clause_text or "tiền nhà" in lower:
                    reserved_label = "Tiền nhà"
                elif "tiết kiệm" in clause_text:
                    reserved_label = "Tiết kiệm"
                else:
                    reserved_label = "Khoản chừa"

            include_bill = (
                "điện" in lower
                or "trả điện" in lower
                or "hóa đơn điện" in lower
            )

            planned_transfers: list[dict[str, object]] = []
            transfer_ambiguous = False
            tf_match = re.search(
                r"(?:gửi|chuyển)\s+(?:cho\s+)?(mẹ|an|bình|minh)\s+([^.!?\n]+)",
                lower,
            )
            if tf_match:
                rec_raw = tf_match.group(1).strip()
                rec_display = "Mẹ" if rec_raw == "mẹ" else rec_raw.capitalize()
                amt_val, amt_ambig = _parse_amount_vnd(tf_match.group(2))
                if amt_ambig:
                    transfer_ambiguous = True
                elif amt_val is not None:
                    planned_transfers.append({
                        "recipientName": rec_display,
                        "amountVnd": amt_val,
                    })

            if reserve_ambiguous or transfer_ambiguous:
                missing_fields = ["reservedVnd"] if reserve_ambiguous else ["amountVnd"]
                return json.dumps(
                    {
                        "intent": "SPENDING_PLAN",
                        "status": "NEED_CLARIFICATION",
                        "slots": {
                            **({"reservedVnd": reserved_vnd} if reserved_vnd is not None else {}),
                            **({"reservedLabel": reserved_label} if reserved_label else {}),
                            **({"includeElectricityBill": True} if include_bill else {}),
                            "plannedTransfers": planned_transfers,
                            "immediateAction": "NONE",
                            "amountAmbiguous": True,
                        },
                        "missingFields": missing_fields,
                        "clarifyingQuestion": (
                            "Số tiền trong kế hoạch chưa rõ đơn vị. Bạn vui lòng nêu rõ "
                            "số tiền bằng VND (ví dụ 2 triệu rưỡi hoặc 500 nghìn)."
                        ),
                    },
                    ensure_ascii=False,
                )

            immediate_action = "NONE"
            if any(
                kw in lower
                for kw in ("trả điện trước", "thanh toán điện trước", "trả tiền điện trước")
            ):
                immediate_action = "PAY_BILL"
                include_bill = True

            plan_slots: dict[str, object] = {
                "immediateAction": immediate_action,
                "plannedTransfers": planned_transfers,
            }
            if reserved_vnd is not None:
                plan_slots["reservedVnd"] = reserved_vnd
            if reserved_label is not None:
                plan_slots["reservedLabel"] = reserved_label
            if include_bill:
                plan_slots["includeElectricityBill"] = True

            return json.dumps(
                {
                    "intent": "SPENDING_PLAN",
                    "status": "PLAN_AND_DRAFT" if immediate_action != "NONE" else "PLAN_ONLY",
                    "slots": plan_slots,
                    "missingFields": [],
                    "clarifyingQuestion": None,
                },
                ensure_ascii=False,
            )

        if "tiền điện" in lower or "hóa đơn điện" in lower or pending_intent == "PAY_BILL":
            period_match = re.search(r"\b(20\d{2}-(?:0[1-9]|1[0-2]))\b", lower)
            if period_match:
                period_key = period_match.group(1)
            elif "tháng trước" in lower or "kỳ trước" in lower:
                period_key = _previous_period_key()
            else:
                period_key = "CURRENT"
            note = _extract_note(user_text)
            bill_slots: dict[str, object] = {
                "billType": "ELECTRICITY",
                "periodKey": period_key,
            }
            if note:
                bill_slots["note"] = note
            return json.dumps(
                {
                    "intent": "PAY_BILL",
                    "status": "READY_FOR_DRAFT",
                    "slots": bill_slots,
                    "missingFields": [],
                    "clarifyingQuestion": None,
                },
                ensure_ascii=False,
            )

        if (
            "vé" in lower
            or "xem phim" in lower
            or "rạp" in lower
            or pending_intent == "CINEMA_CHECKOUT"
        ):
            ticket_match = re.search(r"(\d+)\s*vé\b", lower)
            ticket_count = int(ticket_match.group(1)) if ticket_match else None
            if ticket_count is None and type(pending_slots.get("ticketCount")) is int:
                ticket_count = int(str(pending_slots["ticketCount"]))
            if ticket_count is None and pending_intent == "CINEMA_CHECKOUT":
                bare_match = re.fullmatch(r"\s*(\d+)\s*", lower)
                if bare_match:
                    ticket_count = int(bare_match.group(1))

            include_combo = True if ("combo" in lower or "bắp nước" in lower) else None
            budget_match = re.search(r"(?:dưới|tối\s*đa|ngân\s*sách)\s+(.+)$", lower)
            max_budget: int | None = None
            if budget_match:
                parsed_b, _ = _parse_amount_vnd(budget_match.group(1))
                max_budget = parsed_b
            elif type(pending_slots.get("maxBudgetVnd")) is int:
                max_budget = int(str(pending_slots["maxBudgetVnd"]))

            merchant_query = (
                "Rạp Giá Rẻ Chưa Xác Minh"
                if any(k in lower for k in ("chưa xác minh", "giá rẻ", "unverified"))
                else None
            )
            note = _extract_note(user_text)
            cinema_slots: dict[str, object] = {}
            if ticket_count is not None:
                cinema_slots["ticketCount"] = min(max(ticket_count, 1), 10)
            if include_combo is not None:
                cinema_slots["includeCombo"] = include_combo
            if max_budget is not None:
                cinema_slots["maxBudgetVnd"] = max_budget
            if merchant_query:
                cinema_slots["merchantQuery"] = merchant_query
            if note:
                cinema_slots["note"] = note

            if ticket_count is None and include_combo is not True:
                return json.dumps(
                    {
                        "intent": "CINEMA_CHECKOUT",
                        "status": "NEED_CLARIFICATION",
                        "slots": cinema_slots,
                        "missingFields": ["ticketCount"],
                        "clarifyingQuestion": "Bạn muốn đặt mấy vé xem phim?",
                    },
                    ensure_ascii=False,
                )

            return json.dumps(
                {
                    "intent": "CINEMA_CHECKOUT",
                    "status": "READY_FOR_DRAFT",
                    "slots": cinema_slots,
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

        if (
            pending_intent == "QUERY"
            or any(kw in lower for kw in ("giao dịch", "biên nhận", "chuyển xong chưa"))
        ):
            uuid_match = _UUID_FIND_RE.search(user_text)
            if uuid_match:
                return json.dumps(
                    {
                        "intent": "QUERY",
                        "status": "ANSWER_ONLY",
                        "slots": {
                            "queryType": "TRANSACTION_STATUS",
                            "transactionRef": uuid_match.group(1).lower(),
                        },
                        "missingFields": [],
                        "clarifyingQuestion": None,
                    },
                    ensure_ascii=False,
                )

            ref_match = _EXPLICIT_REF_RE.search(user_text)
            if ref_match:
                return json.dumps(
                    {
                        "intent": "QUERY",
                        "status": "ANSWER_ONLY",
                        "slots": {
                            "queryType": "TRANSACTION_STATUS",
                            "transactionRef": ref_match.group(1),
                        },
                        "missingFields": [],
                        "clarifyingQuestion": None,
                    },
                    ensure_ascii=False,
                )

            if any(cue in lower for cue in _LATEST_TX_CUES):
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

            if pending_intent == "QUERY":
                stripped_ref = user_text.strip()
                if stripped_ref and " " not in stripped_ref and len(stripped_ref) <= 64:
                    return json.dumps(
                        {
                            "intent": "QUERY",
                            "status": "ANSWER_ONLY",
                            "slots": {
                                "queryType": "TRANSACTION_STATUS",
                                "transactionRef": stripped_ref,
                            },
                            "missingFields": [],
                            "clarifyingQuestion": None,
                        },
                        ensure_ascii=False,
                    )

            return json.dumps(
                {
                    "intent": "QUERY",
                    "status": "NEED_CLARIFICATION",
                    "slots": {"queryType": "TRANSACTION_STATUS"},
                    "missingFields": ["transactionRef"],
                    "clarifyingQuestion": (
                        "Bạn muốn kiểm tra giao dịch nào? Vui lòng cung cấp mã giao dịch (UUID) "
                        'hoặc nói rõ "giao dịch gần nhất".'
                    ),
                },
                ensure_ascii=False,
            )

        is_transfer_turn = "chuyển" in lower or pending_intent == "TRANSFER"
        if is_transfer_turn:
            recipient_name = _extract_recipient_name(user_text)
            if recipient_name is None and isinstance(pending_slots.get("recipientName"), str):
                recipient_name = str(pending_slots["recipientName"])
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
