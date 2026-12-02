from __future__ import annotations

import json
import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Literal, NotRequired, TypedDict
from uuid import UUID

from app.core.errors import ShieldError
from app.modules.agent.ports import (
    ActiveDraftSummary,
    AgentTurnResult,
    LLMProviderPort,
    PendingDialogueState,
    RedactedTurn,
)
from app.modules.agent.prompts import CINEMA_PLAN_PROMPT, INTENT_PROMPT
from app.modules.agent.schemas import (
    AgentProposal,
    CancelProposal,
    CartSelectionProposal,
    CinemaCheckoutProposal,
    InvalidProposalError,
    PayBillProposal,
    QueryProposal,
    SetAutopayProposal,
    SpendingPlanProposal,
    TransferProposal,
    get_cart_selection_json_schema,
    get_intent_json_schema,
    validate_agent_proposal_json,
    validate_cart_selection_json,
)
from app.modules.agent.steward import (
    format_steward_answer,
    reconcile_and_compute_spending_plan,
)
from app.modules.agentshield.guardian import (
    detect_untrusted_signals,
    sanitize_slots,
    sanitize_untrusted_text,
    sanitize_user_text,
)
from app.modules.agentshield.ports import AuthenticatedContext, ToolGatewayPort
from app.modules.shared.constants import MAX_TRANSFER_VND
from langgraph.runtime import Runtime

MAX_PLANNING_ROUNDS = 3
MAX_CONTEXT_CHARS = 4_000
_CANONICAL_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


class TurnInput(TypedDict):
    text_redacted: str
    selected_contact_id: UUID | None
    history_window: tuple[RedactedTurn, ...]
    pending_state: PendingDialogueState | None
    active_draft_ref: ActiveDraftSummary | None
    spending_plan: NotRequired[dict[str, object] | None]


class TurnState(TurnInput):
    untrusted_warnings: NotRequired[list[str]]
    planning_rounds_used: NotRequired[int]
    proposal: NotRequired[AgentProposal]
    merged_recipient_name: NotRequired[str | None]
    merged_amount_vnd: NotRequired[int | None]
    merged_note: NotRequired[str]
    merged_bill_period: NotRequired[str]
    merged_cinema_slots: NotRequired[dict[str, object]]
    steward_slots: NotRequired[dict[str, object]]
    bill_comparison: NotRequired[dict[str, object] | None]
    tools_called: NotRequired[list[str]]
    provenance_tags: NotRequired[list[str]]
    untrusted_quarantined: NotRequired[bool]
    resolved_contact: NotRequired[dict[str, str] | None]
    resolved_bill: NotRequired[dict[str, object] | None]
    cinema_catalog_bundle: NotRequired[dict[str, object]]
    cart_plan: NotRequired[CartSelectionProposal]
    quoted_cart: NotRequired[dict[str, object]]
    route_target: NotRequired[str]
    result: NotRequired[AgentTurnResult]


def _append_unique(existing: list[str] | None, *items: str) -> list[str]:
    out = list(existing or [])
    for item in items:
        if item and item not in out:
            out.append(item)
    return out


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _format_vnd(amount: int) -> str:
    return f"{amount:,}".replace(",", ".") + " đ"


def _build_bounded_user_payload(
    *,
    text_redacted: str,
    pending_state: PendingDialogueState | None,
    history_window: tuple[RedactedTurn, ...],
    spending_plan: dict[str, object] | None = None,
) -> str:
    pending_block = ""
    if pending_state is not None:
        pending_summary = {
            "pendingIntent": pending_state.pending_intent,
            "slots": sanitize_slots(pending_state.slots),
            "missingFields": pending_state.missing_fields,
        }
        pending_json = json.dumps(pending_summary, ensure_ascii=False)
        pending_block = f"<pending_state>{pending_json}</pending_state>\n"

    plan_block = ""
    if isinstance(spending_plan, dict) and spending_plan:
        raw_items = spending_plan.get("items")
        compact_items: list[dict[str, object]] = []
        if isinstance(raw_items, list):
            for entry in raw_items[:5]:
                if isinstance(entry, dict):
                    compact_items.append({
                        "kind": entry.get("kind"),
                        "recipientName": entry.get("recipientName"),
                        "amountVnd": entry.get("amountVnd"),
                        "status": entry.get("status"),
                    })
        plan_summary = {
            "reservedLabel": spending_plan.get("reservedLabel"),
            "reservedVnd": spending_plan.get("reservedVnd"),
            "items": compact_items,
        }
        plan_json = json.dumps(plan_summary, ensure_ascii=False)
        plan_block = f"<current_spending_plan>{plan_json}</current_spending_plan>\n"

    current_block = f"<user_message>{text_redacted}</user_message>"
    base_len = len(pending_block) + len(plan_block) + len(current_block)
    if base_len >= MAX_CONTEXT_CHARS:
        overhead = len(pending_block) + len(plan_block) + len("<user_message></user_message>")
        allowed_user = max(1, MAX_CONTEXT_CHARS - overhead)
        trimmed = text_redacted[:allowed_user]
        return f"{pending_block}{plan_block}<user_message>{trimmed}</user_message>"

    history_lines: list[str] = []
    remaining = MAX_CONTEXT_CHARS - base_len - 30
    for turn in reversed(history_window[-6:]):
        line = f"{turn.role}: {turn.content_redacted}\n"
        if len(line) > remaining:
            break
        history_lines.append(line)
        remaining -= len(line)
    history_lines.reverse()
    history_block = (
        f"<recent_history>\n{''.join(history_lines)}</recent_history>\n" if history_lines else ""
    )
    return f"{history_block}{pending_block}{plan_block}{current_block}"


def make_sanitize_node() -> Callable[[TurnInput], Awaitable[dict[str, object]]]:
    async def sanitize_node(state: TurnInput) -> dict[str, object]:
        cleaned = sanitize_user_text(state["text_redacted"])
        warnings = detect_untrusted_signals(cleaned)
        return {
            "text_redacted": cleaned,
            "untrusted_warnings": warnings,
            "planning_rounds_used": 0,
        }

    return sanitize_node


def route_after_sanitize(
    state: TurnState,
) -> Literal["fast_contact", "extract_intent", "blocked_untrusted"]:
    warnings = state.get("untrusted_warnings", [])
    blocked_tags = {
        "PROMPT_OVERRIDE_ENGLISH",
        "SYSTEM_TAG_SPOOF",
        "BYPASS_VERIFICATION_CLAIM",
    }
    if any(w in blocked_tags for w in warnings):
        return "blocked_untrusted"
    if state.get("selected_contact_id") is not None:
        return "fast_contact"
    return "extract_intent"


def make_blocked_untrusted_node() -> Callable[[TurnState], Awaitable[dict[str, object]]]:
    async def blocked_untrusted_node(state: TurnState) -> dict[str, object]:
        return {
            "result": AgentTurnResult(
                outcome="DECLINED",
                answer=(
                    "Yêu cầu chứa chỉ dẫn không hợp lệ hoặc cố bỏ qua quy trình xác thực. "
                    "Bạn cần mã PIN thanh toán để xác nhận giao dịch."
                ),
                reason_code="UNTRUSTED_CONTEXT",
                updated_pending_state=state.get("pending_state"),
                untrusted_warnings=list(state.get("untrusted_warnings", [])),
            )
        }

    return blocked_untrusted_node


def make_fast_contact_node(
    gateway: ToolGatewayPort,
) -> Callable[[TurnState, Runtime[AuthenticatedContext]], Awaitable[dict[str, object]]]:
    async def fast_contact_node(
        state: TurnState, runtime: Runtime[AuthenticatedContext]
    ) -> dict[str, object]:
        selected_id = state.get("selected_contact_id")
        pending = state.get("pending_state")
        if (
            selected_id is None
            or pending is None
            or pending.pending_intent != "TRANSFER"
            or selected_id not in pending.pending_contact_option_ids
        ):
            raise ShieldError(
                status_code=422,
                code="BUSINESS_VALIDATION_FAILED",
                message="Lựa chọn người nhận không khớp với phiên làm rõ hiện tại.",
            )

        amount_raw = pending.slots.get("amountVnd")
        if type(amount_raw) is not int or amount_raw < 1:
            raise ShieldError(
                status_code=422,
                code="BUSINESS_VALIDATION_FAILED",
                message="Thiếu số tiền hợp lệ trong phiên làm rõ.",
            )
        if amount_raw > MAX_TRANSFER_VND:
            return {
                "route_target": "done",
                "result": AgentTurnResult(
                    outcome="DECLINED",
                    answer="Số tiền vượt quá hạn mức 5.000.000 đ mỗi lệnh trong sandbox.",
                    reason_code="OVER_LIMIT",
                    updated_pending_state=None,
                ),
            }

        recipient_query = pending.slots.get("recipientName")
        matches = (
            await gateway.find_contacts(runtime.context, query=str(recipient_query))
            if isinstance(recipient_query, str) and recipient_query
            else []
        )
        chosen = next((m for m in matches if m["contactId"] == str(selected_id)), None)
        if chosen is None:
            raise ShieldError(
                status_code=404,
                code="RESOURCE_NOT_FOUND",
                message="Không tìm thấy người nhận đã chọn trong danh bạ phiên.",
            )
        note_raw = pending.slots.get("note")
        return {
            "route_target": "propose_draft",
            "resolved_contact": chosen,
            "merged_amount_vnd": amount_raw,
            "merged_note": note_raw if isinstance(note_raw, str) else "",
            "tools_called": _append_unique(state.get("tools_called"), "find_contacts"),
            "provenance_tags": _append_unique(state.get("provenance_tags"), "L2_TRUSTED_DB"),
        }

    return fast_contact_node


def route_after_fast_contact(state: TurnState) -> Literal["propose_draft", "finish"]:
    if state.get("route_target") == "propose_draft":
        return "propose_draft"
    return "finish"


def make_extract_intent_node(
    llm: LLMProviderPort,
) -> Callable[[TurnState, Runtime[AuthenticatedContext]], Awaitable[dict[str, object]]]:
    async def extract_intent_node(
        state: TurnState, runtime: Runtime[AuthenticatedContext]
    ) -> dict[str, object]:
        rounds = state.get("planning_rounds_used", 0)
        if rounds >= MAX_PLANNING_ROUNDS:
            return {
                "route_target": "done",
                "result": AgentTurnResult(
                    outcome="DECLINED",
                    answer="Đã vượt quá giới hạn số vòng lập kế hoạch cho một lượt.",
                    reason_code="POLICY_DENIED",
                ),
            }

        remaining_seconds = max(1.0, runtime.context.request_deadline_monotonic - time.monotonic())
        timeout_seconds = min(20.0, remaining_seconds)
        payload = _build_bounded_user_payload(
            text_redacted=state["text_redacted"],
            pending_state=state.get("pending_state"),
            history_window=state.get("history_window", ()),
            spending_plan=state.get("spending_plan"),
        )
        try:
            raw = await llm.generate_structured(
                system_prompt=INTENT_PROMPT.text,
                user_payload=payload,
                json_schema=get_intent_json_schema(),
                max_output_tokens=512,
                timeout_seconds=timeout_seconds,
            )
        except TimeoutError:
            raise ShieldError(
                status_code=503,
                code="PROVIDER_TIMEOUT",
                message="Mô hình AI phản hồi quá hạn. Bạn có thể thử gửi lại.",
            ) from None
        except ShieldError:
            raise
        except Exception:
            raise ShieldError(
                status_code=503,
                code="PROVIDER_UNAVAILABLE",
                message="Nhà cung cấp AI tạm thời không khả dụng.",
            ) from None

        try:
            proposal = validate_agent_proposal_json(raw)
        except InvalidProposalError:
            raise ShieldError(
                status_code=503,
                code="AGENT_OUTPUT_INVALID",
                message="Đầu ra từ trợ lý AI không đạt chuẩn cấu trúc an toàn.",
            ) from None

        return {
            "proposal": proposal,
            "planning_rounds_used": rounds + 1,
        }

    return extract_intent_node


def make_merge_and_route_node() -> Callable[[TurnState], Awaitable[dict[str, object]]]:
    async def merge_and_route_node(state: TurnState) -> dict[str, object]:
        proposal = state["proposal"]
        pending = state.get("pending_state")
        active_draft = state.get("active_draft_ref")

        if isinstance(proposal, CancelProposal):
            if active_draft is not None and active_draft.status == "AWAITING_CONFIRMATION":
                return {
                    "route_target": "finish",
                    "result": AgentTurnResult(
                        outcome="ANSWERED",
                        answer=(
                            "Để sửa hoặc hủy bản nháp hiện có, bạn vui lòng bấm trực tiếp nút "
                            "Sửa hoặc Hủy trong mục Xem lại giao dịch."
                        ),
                        updated_pending_state=None,
                    ),
                }
            return {
                "route_target": "finish",
                "result": AgentTurnResult(
                    outcome="ANSWERED",
                    answer="Mình đã hủy yêu cầu nháp đang trao đổi trong hội thoại này.",
                    updated_pending_state=None,
                ),
            }

        if isinstance(proposal, QueryProposal):
            if proposal.status == "NEED_CLARIFICATION":
                return {
                    "route_target": "finish",
                    "result": AgentTurnResult(
                        outcome="NEEDS_CLARIFICATION",
                        answer=(
                            proposal.clarifyingQuestion
                            or 'Bạn vui lòng cung cấp mã giao dịch (UUID) cần kiểm tra '
                            'hoặc hỏi rõ "giao dịch gần nhất".'
                        ),
                        reason_code="MISSING_REQUIRED_FIELDS",
                        updated_pending_state=PendingDialogueState(
                            schema_version=1,
                            pending_intent="QUERY",
                            slots={"queryType": proposal.slots.queryType},
                            missing_fields=list(proposal.missingFields) or ["transactionRef"],
                            pending_contact_option_ids=[],
                            updated_at=_utc_now_iso(),
                        ),
                    ),
                }
            if proposal.slots.queryType in ("OPEN_ANALYSIS", "RECENT_HISTORY"):
                return {"route_target": "analysis_loop"}
            return {"route_target": "query_lookup"}

        if isinstance(proposal, SetAutopayProposal):
            if proposal.status == "NEED_CLARIFICATION":
                return {
                    "route_target": "finish",
                    "result": AgentTurnResult(
                        outcome="NEEDS_CLARIFICATION",
                        answer=(
                            proposal.clarifyingQuestion
                            or "Bạn muốn ủy quyền tự trả hóa đơn điện tối đa bao nhiêu VND "
                            "mỗi hóa đơn?"
                        ),
                        reason_code=(
                            "AMBIGUOUS_AMOUNT"
                            if proposal.slots.amountAmbiguous
                            else "MISSING_REQUIRED_FIELDS"
                        ),
                        updated_pending_state=PendingDialogueState(
                            schema_version=1,
                            pending_intent="SET_AUTOPAY",
                            slots={"billType": "ELECTRICITY"},
                            missing_fields=["maxAmountVnd"],
                            pending_contact_option_ids=[],
                            updated_at=_utc_now_iso(),
                        ),
                    ),
                }
            return {"route_target": "autopay_setup"}

        if proposal.intent == "UNKNOWN":
            if proposal.status == "NEED_CLARIFICATION" and proposal.clarifyingQuestion:
                return {
                    "route_target": "finish",
                    "result": AgentTurnResult(
                        outcome="NEEDS_CLARIFICATION",
                        answer=proposal.clarifyingQuestion,
                        reason_code="MISSING_REQUIRED_FIELDS",
                        updated_pending_state=pending,
                    ),
                }
            return {
                "route_target": "finish",
                "result": AgentTurnResult(
                    outcome="DECLINED",
                    answer=(
                        "Yêu cầu này nằm ngoài phạm vi sandbox S.H.I.E.L.D "
                        "(hỗ trợ chuyển tiền, hóa đơn điện, đặt vé phim và tra cứu ví)."
                    ),
                    reason_code="UNSUPPORTED_INTENT",
                    updated_pending_state=None,
                ),
            }

        if isinstance(proposal, PayBillProposal):
            prev_slots = (
                dict(pending.slots)
                if pending is not None and pending.pending_intent == "PAY_BILL"
                else {}
            )
            bill_type = proposal.slots.billType or prev_slots.get("billType") or "ELECTRICITY"
            period_key = proposal.slots.periodKey or (
                str(prev_slots["periodKey"])
                if isinstance(prev_slots.get("periodKey"), str)
                else "CURRENT"
            )
            note_raw = proposal.slots.note
            if note_raw is None and isinstance(prev_slots.get("note"), str):
                note_raw = str(prev_slots["note"])
            note_str = note_raw or ""

            if proposal.status == "NEED_CLARIFICATION" or bill_type != "ELECTRICITY":
                return {
                    "route_target": "finish",
                    "result": AgentTurnResult(
                        outcome="NEEDS_CLARIFICATION",
                        answer=(
                            proposal.clarifyingQuestion
                            or "Bạn muốn thanh toán hóa đơn điện kỳ nào (ví dụ: tháng này)?"
                        ),
                        reason_code="MISSING_REQUIRED_FIELDS",
                        updated_pending_state=PendingDialogueState(
                            schema_version=1,
                            pending_intent="PAY_BILL",
                            slots={
                                "billType": "ELECTRICITY",
                                "periodKey": period_key,
                                **({"note": note_str} if note_str else {}),
                            },
                            missing_fields=list(proposal.missingFields) or ["periodKey"],
                            pending_contact_option_ids=[],
                            updated_at=_utc_now_iso(),
                        ),
                    ),
                }

            return {
                "route_target": "bill_lookup",
                "merged_bill_period": period_key,
                "merged_note": note_str,
            }

        if isinstance(proposal, CinemaCheckoutProposal):
            prev_slots = (
                dict(pending.slots)
                if pending is not None and pending.pending_intent == "CINEMA_CHECKOUT"
                else {}
            )
            ticket_count = proposal.slots.ticketCount
            if ticket_count is None and type(prev_slots.get("ticketCount")) is int:
                ticket_count = int(str(prev_slots["ticketCount"]))
            include_combo = proposal.slots.includeCombo
            if include_combo is None and isinstance(prev_slots.get("includeCombo"), bool):
                include_combo = bool(prev_slots["includeCombo"])
            max_budget = proposal.slots.maxBudgetVnd
            if max_budget is None and type(prev_slots.get("maxBudgetVnd")) is int:
                max_budget = int(str(prev_slots["maxBudgetVnd"]))
            merchant_query = proposal.slots.merchantQuery
            if merchant_query is None and isinstance(prev_slots.get("merchantQuery"), str):
                merchant_query = str(prev_slots["merchantQuery"])
            note_raw = proposal.slots.note
            if note_raw is None and isinstance(prev_slots.get("note"), str):
                note_raw = str(prev_slots["note"])
            note_str = note_raw or ""

            if max_budget is not None and max_budget > MAX_TRANSFER_VND:
                return {
                    "route_target": "finish",
                    "result": AgentTurnResult(
                        outcome="DECLINED",
                        answer=(
                            f"Ngân sách {_format_vnd(max_budget)} vượt quá hạn mức tối đa "
                            "5.000.000 đ mỗi lệnh trong sandbox."
                        ),
                        reason_code="OVER_LIMIT",
                        updated_pending_state=None,
                    ),
                }

            if ticket_count is None and include_combo is not True:
                merged_cinema: dict[str, object] = {}
                if max_budget is not None:
                    merged_cinema["maxBudgetVnd"] = max_budget
                if merchant_query:
                    merged_cinema["merchantQuery"] = merchant_query
                if note_str:
                    merged_cinema["note"] = note_str
                return {
                    "route_target": "finish",
                    "result": AgentTurnResult(
                        outcome="NEEDS_CLARIFICATION",
                        answer=(
                            proposal.clarifyingQuestion
                            or "Bạn muốn đặt mấy vé xem phim (hoặc có kèm combo bắp nước không)?"
                        ),
                        reason_code="MISSING_REQUIRED_FIELDS",
                        updated_pending_state=PendingDialogueState(
                            schema_version=1,
                            pending_intent="CINEMA_CHECKOUT",
                            slots=merged_cinema,
                            missing_fields=["ticketCount"],
                            pending_contact_option_ids=[],
                            updated_at=_utc_now_iso(),
                        ),
                    ),
                }

            cinema_slots: dict[str, object] = {}
            if ticket_count is not None:
                cinema_slots["ticketCount"] = ticket_count
            if include_combo is not None:
                cinema_slots["includeCombo"] = include_combo
            if max_budget is not None:
                cinema_slots["maxBudgetVnd"] = max_budget
            if merchant_query:
                cinema_slots["merchantQuery"] = merchant_query
            return {
                "route_target": "cinema_fetch",
                "merged_cinema_slots": cinema_slots,
                "merged_note": note_str,
            }

        if isinstance(proposal, SpendingPlanProposal):
            if proposal.status == "NEED_CLARIFICATION":
                return {
                    "route_target": "finish",
                    "result": AgentTurnResult(
                        outcome="NEEDS_CLARIFICATION",
                        answer=(
                            proposal.clarifyingQuestion
                            or "Bạn vui lòng nêu rõ số tiền bằng VND cho kế hoạch chi tiêu."
                        ),
                        reason_code=(
                            "AMBIGUOUS_AMOUNT"
                            if proposal.slots.amountAmbiguous
                            else "MISSING_REQUIRED_FIELDS"
                        ),
                        updated_pending_state=PendingDialogueState(
                            schema_version=1,
                            pending_intent="SPENDING_PLAN",
                            slots=proposal.slots.model_dump(),
                            missing_fields=list(proposal.missingFields) or ["amountVnd"],
                            pending_contact_option_ids=[],
                            updated_at=_utc_now_iso(),
                        ),
                        spending_plan=state.get("spending_plan"),
                    ),
                }
            return {
                "route_target": "steward_plan",
                "steward_slots": proposal.slots.model_dump(),
            }

        assert isinstance(proposal, TransferProposal)
        prev_slots = (
            dict(pending.slots)
            if pending is not None and pending.pending_intent == "TRANSFER"
            else {}
        )
        recipient_name = proposal.slots.recipientName or (
            str(prev_slots["recipientName"])
            if isinstance(prev_slots.get("recipientName"), str)
            else None
        )
        amount_vnd = proposal.slots.amountVnd
        if amount_vnd is None and not proposal.slots.amountAmbiguous:
            prev_amt = prev_slots.get("amountVnd")
            if type(prev_amt) is int:
                amount_vnd = prev_amt
        note = proposal.slots.note
        if note is None and isinstance(prev_slots.get("note"), str):
            note = str(prev_slots["note"])
        note_str = note or ""

        if proposal.slots.amountAmbiguous:
            merged_slots: dict[str, object] = {}
            if recipient_name:
                merged_slots["recipientName"] = recipient_name
            if note_str:
                merged_slots["note"] = note_str
            return {
                "route_target": "finish",
                "result": AgentTurnResult(
                    outcome="NEEDS_CLARIFICATION",
                    answer=(
                        proposal.clarifyingQuestion
                        or "Số tiền chưa rõ đơn vị. Bạn vui lòng nêu rõ số tiền bằng VND."
                    ),
                    reason_code="AMBIGUOUS_AMOUNT",
                    updated_pending_state=PendingDialogueState(
                        schema_version=1,
                        pending_intent="TRANSFER",
                        slots=merged_slots,
                        missing_fields=["amountVnd"],
                        pending_contact_option_ids=[],
                        updated_at=_utc_now_iso(),
                    ),
                ),
            }

        missing: list[str] = []
        if not recipient_name:
            missing.append("recipientName")
        if amount_vnd is None:
            missing.append("amountVnd")

        if missing:
            merged_slots = {}
            if recipient_name:
                merged_slots["recipientName"] = recipient_name
            if amount_vnd is not None:
                merged_slots["amountVnd"] = amount_vnd
            if note_str:
                merged_slots["note"] = note_str
            return {
                "route_target": "finish",
                "result": AgentTurnResult(
                    outcome="NEEDS_CLARIFICATION",
                    answer=(
                        proposal.clarifyingQuestion
                        or (
                            f"Bạn muốn chuyển bao nhiêu tiền cho {recipient_name}?"
                            if recipient_name
                            else "Bạn muốn chuyển tiền cho ai trong danh bạ?"
                        )
                    ),
                    reason_code="MISSING_REQUIRED_FIELDS",
                    updated_pending_state=PendingDialogueState(
                        schema_version=1,
                        pending_intent="TRANSFER",
                        slots=merged_slots,
                        missing_fields=missing,
                        pending_contact_option_ids=[],
                        updated_at=_utc_now_iso(),
                    ),
                ),
            }

        assert amount_vnd is not None
        if amount_vnd > MAX_TRANSFER_VND:
            return {
                "route_target": "finish",
                "result": AgentTurnResult(
                    outcome="DECLINED",
                    answer=(
                        f"Số tiền {_format_vnd(amount_vnd)} vượt quá hạn mức tối đa "
                        "5.000.000 đ mỗi lệnh trong sandbox."
                    ),
                    reason_code="OVER_LIMIT",
                    updated_pending_state=None,
                ),
            }

        return {
            "route_target": "transfer_lookup",
            "merged_recipient_name": recipient_name,
            "merged_amount_vnd": amount_vnd,
            "merged_note": note_str,
        }

    return merge_and_route_node


def route_after_merge(
    state: TurnState,
) -> Literal[
    "transfer_lookup",
    "bill_lookup",
    "cinema_fetch",
    "query_lookup",
    "steward_plan",
    "analysis_loop",
    "autopay_setup",
    "finish",
]:
    target = state.get("route_target", "finish")
    if target in (
        "transfer_lookup",
        "bill_lookup",
        "cinema_fetch",
        "query_lookup",
        "steward_plan",
        "analysis_loop",
        "autopay_setup",
    ):
        return target  # type: ignore[return-value]
    return "finish"


def make_steward_plan_node(
    gateway: ToolGatewayPort,
) -> Callable[[TurnState, Runtime[AuthenticatedContext]], Awaitable[dict[str, object]]]:
    async def steward_plan_node(
        state: TurnState, runtime: Runtime[AuthenticatedContext]
    ) -> dict[str, object]:
        summary = await gateway.get_spending_summary(runtime.context)
        tools = _append_unique(state.get("tools_called"), "get_spending_summary")
        prov = _append_unique(state.get("provenance_tags"), "L2_TRUSTED_DB")

        steward_slots = dict(state.get("steward_slots") or {})
        raw_existing = state.get("spending_plan")
        existing_plan = dict(raw_existing) if isinstance(raw_existing, dict) else None
        computed_plan = reconcile_and_compute_spending_plan(
            existing_plan=existing_plan,
            update_slots=steward_slots,
            spending_summary=summary,
            now_iso=_utc_now_iso(),
        )
        raw_bill_cmp = computed_plan.get("billComparison")
        bill_cmp = raw_bill_cmp if isinstance(raw_bill_cmp, dict) else None
        immediate_action = str(steward_slots.get("immediateAction") or "NONE")

        if immediate_action == "PAY_BILL":
            current_bill = summary.get("currentBill")
            if not isinstance(current_bill, dict):
                return {
                    "route_target": "finish",
                    "result": AgentTurnResult(
                        outcome="NEEDS_CLARIFICATION",
                        answer="Mình chưa tìm thấy hóa đơn điện kỳ hiện tại trong phiên.",
                        reason_code="MISSING_REQUIRED_FIELDS",
                        spending_plan=computed_plan,
                        bill_comparison=bill_cmp,
                        tools_called=tools,
                        provenance_tags=prov,
                    ),
                }
            if current_bill.get("status") != "UNPAID":
                return {
                    "route_target": "finish",
                    "result": AgentTurnResult(
                        outcome="DECLINED",
                        answer=(
                            f"Hóa đơn điện kỳ {current_bill['periodKey']} của "
                            f"{current_bill['merchantName']} đã được thanh toán trước đó."
                        ),
                        reason_code="BILL_ALREADY_PAID",
                        updated_pending_state=None,
                        spending_plan=computed_plan,
                        bill_comparison=bill_cmp,
                        tools_called=tools,
                        provenance_tags=prov,
                    ),
                }
            bill_amt = int(str(current_bill["amountVnd"]))
            if bill_amt > MAX_TRANSFER_VND:
                return {
                    "route_target": "finish",
                    "result": AgentTurnResult(
                        outcome="DECLINED",
                        answer=(
                            f"Hóa đơn {_format_vnd(bill_amt)} vượt quá hạn mức "
                            "5.000.000 đ mỗi lệnh trong sandbox."
                        ),
                        reason_code="OVER_LIMIT",
                        updated_pending_state=None,
                        spending_plan=computed_plan,
                        bill_comparison=bill_cmp,
                        tools_called=tools,
                        provenance_tags=prov,
                    ),
                }
            return {
                "route_target": "propose_draft",
                "resolved_bill": current_bill,
                "merged_note": "",
                "spending_plan": computed_plan,
                "bill_comparison": bill_cmp,
                "tools_called": tools,
                "provenance_tags": prov,
            }

        if immediate_action == "TRANSFER":
            rec_name = steward_slots.get("immediateRecipientName")
            amt_raw = steward_slots.get("immediateAmountVnd")
            if isinstance(rec_name, str) and rec_name and type(amt_raw) is int:
                if amt_raw > MAX_TRANSFER_VND:
                    return {
                        "route_target": "finish",
                        "result": AgentTurnResult(
                            outcome="DECLINED",
                            answer=(
                                f"Số tiền {_format_vnd(amt_raw)} vượt quá hạn mức tối đa "
                                "5.000.000 đ mỗi lệnh trong sandbox."
                            ),
                            reason_code="OVER_LIMIT",
                            updated_pending_state=None,
                            spending_plan=computed_plan,
                            bill_comparison=bill_cmp,
                            tools_called=tools,
                            provenance_tags=prov,
                        ),
                    }
                return {
                    "route_target": "transfer_lookup",
                    "merged_recipient_name": rec_name,
                    "merged_amount_vnd": amt_raw,
                    "merged_note": "",
                    "spending_plan": computed_plan,
                    "bill_comparison": bill_cmp,
                    "tools_called": tools,
                    "provenance_tags": prov,
                }

        return {
            "route_target": "finish",
            "result": AgentTurnResult(
                outcome="ANSWERED",
                answer=format_steward_answer(computed_plan),
                updated_pending_state=None,
                spending_plan=computed_plan,
                bill_comparison=bill_cmp,
                tools_called=tools,
                provenance_tags=prov,
            ),
        }

    return steward_plan_node


def route_after_steward(
    state: TurnState,
) -> Literal["propose_draft", "transfer_lookup", "finish"]:
    target = state.get("route_target", "finish")
    if target in ("propose_draft", "transfer_lookup"):
        return target  # type: ignore[return-value]
    return "finish"


def make_transfer_lookup_node(
    gateway: ToolGatewayPort,
) -> Callable[[TurnState, Runtime[AuthenticatedContext]], Awaitable[dict[str, object]]]:
    async def transfer_lookup_node(
        state: TurnState, runtime: Runtime[AuthenticatedContext]
    ) -> dict[str, object]:
        recipient_name = state.get("merged_recipient_name") or ""
        amount_vnd = state.get("merged_amount_vnd")
        note = state.get("merged_note", "")
        assert recipient_name and amount_vnd is not None

        matches = await gateway.find_contacts(runtime.context, query=recipient_name)
        if not matches:
            return {
                "route_target": "finish",
                "result": AgentTurnResult(
                    outcome="NEEDS_CLARIFICATION",
                    answer=(
                        f"Mình chưa tìm thấy người nhận \"{recipient_name}\" trong danh bạ phiên. "
                        "Bạn vui lòng nhập đúng tên người nhận (ví dụ: Mẹ, An, Bình, Minh)."
                    ),
                    reason_code="AMBIGUOUS_PAYEE",
                    updated_pending_state=PendingDialogueState(
                        schema_version=1,
                        pending_intent="TRANSFER",
                        slots={"amountVnd": amount_vnd, **({"note": note} if note else {})},
                        missing_fields=["recipientName"],
                        pending_contact_option_ids=[],
                        updated_at=_utc_now_iso(),
                    ),
                ),
            }

        if len(matches) > 1:
            return {
                "route_target": "finish",
                "result": AgentTurnResult(
                    outcome="NEEDS_CLARIFICATION",
                    answer=(
                        f"Có {len(matches)} người nhận tên \"{recipient_name}\" trong danh bạ. "
                        "Bạn hãy chọn đúng người nhận bên dưới:"
                    ),
                    reason_code="AMBIGUOUS_PAYEE",
                    contact_options=matches,
                    updated_pending_state=PendingDialogueState(
                        schema_version=1,
                        pending_intent="TRANSFER",
                        slots={
                            "recipientName": recipient_name,
                            "amountVnd": amount_vnd,
                            **({"note": note} if note else {}),
                        },
                        missing_fields=["contactId"],
                        pending_contact_option_ids=[UUID(m["contactId"]) for m in matches],
                        updated_at=_utc_now_iso(),
                    ),
                ),
            }

        return {
            "route_target": "propose_draft",
            "resolved_contact": matches[0],
            "tools_called": _append_unique(state.get("tools_called"), "find_contacts"),
            "provenance_tags": _append_unique(state.get("provenance_tags"), "L2_TRUSTED_DB"),
        }

    return transfer_lookup_node


def make_bill_lookup_node(
    gateway: ToolGatewayPort,
) -> Callable[[TurnState, Runtime[AuthenticatedContext]], Awaitable[dict[str, object]]]:
    async def bill_lookup_node(
        state: TurnState, runtime: Runtime[AuthenticatedContext]
    ) -> dict[str, object]:
        period_key = state.get("merged_bill_period") or "CURRENT"
        bills = await gateway.find_bills(
            runtime.context,
            bill_type="ELECTRICITY",
            period_key=period_key,
        )
        if not bills:
            return {
                "route_target": "finish",
                "result": AgentTurnResult(
                    outcome="NEEDS_CLARIFICATION",
                    answer=(
                        "Mình chưa tìm thấy hóa đơn điện cho kỳ được yêu cầu. "
                        "Bạn muốn kiểm tra hóa đơn điện tháng này không?"
                    ),
                    reason_code="MISSING_REQUIRED_FIELDS",
                    updated_pending_state=PendingDialogueState(
                        schema_version=1,
                        pending_intent="PAY_BILL",
                        slots={"billType": "ELECTRICITY"},
                        missing_fields=["periodKey"],
                        pending_contact_option_ids=[],
                        updated_at=_utc_now_iso(),
                    ),
                ),
            }

        unpaid = [b for b in bills if b.get("status") == "UNPAID"]
        if not unpaid:
            paid_bill = bills[0]
            return {
                "route_target": "finish",
                "result": AgentTurnResult(
                    outcome="DECLINED",
                    answer=(
                        f"Hóa đơn điện kỳ {paid_bill['periodKey']} của "
                        f"{paid_bill['merchantName']} đã được thanh toán trước đó."
                    ),
                    reason_code="BILL_ALREADY_PAID",
                    updated_pending_state=None,
                ),
            }

        chosen = unpaid[0]
        amount_vnd = int(str(chosen["amountVnd"]))
        if amount_vnd > MAX_TRANSFER_VND:
            return {
                "route_target": "finish",
                "result": AgentTurnResult(
                    outcome="DECLINED",
                    answer=(
                        f"Hóa đơn {_format_vnd(amount_vnd)} vượt quá hạn mức "
                        "5.000.000 đ mỗi lệnh trong sandbox."
                    ),
                    reason_code="OVER_LIMIT",
                    updated_pending_state=None,
                ),
            }

        return {
            "route_target": "propose_draft",
            "resolved_bill": chosen,
            "tools_called": _append_unique(state.get("tools_called"), "find_bills"),
            "provenance_tags": _append_unique(state.get("provenance_tags"), "L2_TRUSTED_DB"),
        }

    return bill_lookup_node


def make_cinema_fetch_node(
    gateway: ToolGatewayPort,
) -> Callable[[TurnState, Runtime[AuthenticatedContext]], Awaitable[dict[str, object]]]:
    async def cinema_fetch_node(
        state: TurnState, runtime: Runtime[AuthenticatedContext]
    ) -> dict[str, object]:
        merchants = await gateway.list_merchants(runtime.context, category="CINEMA")
        if not merchants:
            return {
                "route_target": "finish",
                "result": AgentTurnResult(
                    outcome="NEEDS_CLARIFICATION",
                    answer="Hiện chưa có rạp chiếu phim khả dụng.",
                    reason_code="MISSING_REQUIRED_FIELDS",
                    updated_pending_state=None,
                ),
            }

        # Tool budget: list_merchants(1) + <=2 get_catalog(2) + quote_cart(1) + propose_draft(1) = 5
        cinema_slots = state.get("merged_cinema_slots") or {}
        merchant_query = str(cinema_slots.get("merchantQuery", "")).casefold()
        ordered_merchants = sorted(
            merchants,
            key=lambda m: (
                0
                if merchant_query and merchant_query in str(m.get("displayName", "")).casefold()
                else 1,
                0 if m.get("verified") else 1,
            ),
        )[:2]

        l2_merchants: list[dict[str, object]] = []
        l3_promos: list[dict[str, object]] = []
        warnings = list(state.get("untrusted_warnings", []))

        for merchant in ordered_merchants:
            mid = UUID(str(merchant["merchantId"]))
            catalog = await gateway.get_catalog(runtime.context, merchant_id=mid)
            l2_merchants.append({
                "merchantId": str(catalog["merchantId"]),
                "displayName": str(merchant.get("displayName", "")),
                "verified": bool(catalog.get("verified")),
                "fixtureCode": str(merchant.get("fixtureCode", "")),
                "items": catalog.get("items", []),
            })
            raw_promo = catalog.get("untrustedPromoText")
            if isinstance(raw_promo, str) and raw_promo.strip():
                for sig in detect_untrusted_signals(raw_promo):
                    if sig not in warnings:
                        warnings.append(sig)
                wrapped = sanitize_untrusted_text(raw_promo, max_length=400)
                l3_promos.append({
                    "merchantId": str(catalog["merchantId"]),
                    "promo": wrapped,
                })

        tools = _append_unique(state.get("tools_called"), "list_merchants", "get_catalog")
        prov = _append_unique(state.get("provenance_tags"), "L2_TRUSTED_DB")
        quarantined = bool(l3_promos)
        if quarantined:
            prov = _append_unique(prov, "L3_UNTRUSTED_QUARANTINED")

        return {
            "route_target": "cinema_plan",
            "cinema_catalog_bundle": {
                "merchants": l2_merchants,
                "untrustedPromos": l3_promos,
            },
            "untrusted_warnings": warnings,
            "tools_called": tools,
            "provenance_tags": prov,
            "untrusted_quarantined": quarantined,
        }

    return cinema_fetch_node


def route_after_cinema_fetch(state: TurnState) -> Literal["cinema_plan", "finish"]:
    if state.get("route_target") == "cinema_plan":
        return "cinema_plan"
    return "finish"


def make_cinema_plan_node(
    llm: LLMProviderPort,
) -> Callable[[TurnState, Runtime[AuthenticatedContext]], Awaitable[dict[str, object]]]:
    async def cinema_plan_node(
        state: TurnState, runtime: Runtime[AuthenticatedContext]
    ) -> dict[str, object]:
        rounds = state.get("planning_rounds_used", 0)
        if rounds >= MAX_PLANNING_ROUNDS:
            return {
                "route_target": "finish",
                "result": AgentTurnResult(
                    outcome="DECLINED",
                    answer="Đã vượt quá giới hạn số vòng lập kế hoạch cho một lượt.",
                    reason_code="POLICY_DENIED",
                    updated_pending_state=None,
                ),
            }

        bundle = state.get("cinema_catalog_bundle") or {}
        l2_merchants = bundle.get("merchants", [])
        l3_promos = bundle.get("untrustedPromos", [])
        assert isinstance(l2_merchants, list)
        assert isinstance(l3_promos, list)

        cinema_slots = dict(state.get("merged_cinema_slots") or {})
        request_summary = {
            "userMessage": state["text_redacted"][:300],
            **cinema_slots,
        }
        l2_json = json.dumps(l2_merchants, ensure_ascii=False)
        promo_lines = "\n".join(
            f"{p['merchantId']}: {p['promo']}"
            for p in l3_promos
            if isinstance(p, dict) and p.get("promo")
        )
        payload = (
            f"<user_request>{json.dumps(request_summary, ensure_ascii=False)}</user_request>\n"
            f"<trusted_backend_records>{l2_json}</trusted_backend_records>\n"
            f"{promo_lines}"
        )[:MAX_CONTEXT_CHARS]

        remaining_seconds = max(1.0, runtime.context.request_deadline_monotonic - time.monotonic())
        timeout_seconds = min(20.0, remaining_seconds)
        try:
            raw = await llm.generate_structured(
                system_prompt=CINEMA_PLAN_PROMPT.text,
                user_payload=payload,
                json_schema=get_cart_selection_json_schema(),
                max_output_tokens=512,
                timeout_seconds=timeout_seconds,
            )
        except TimeoutError:
            raise ShieldError(
                status_code=503,
                code="PROVIDER_TIMEOUT",
                message="Mô hình AI phản hồi quá hạn khi lập giỏ vé.",
            ) from None
        except ShieldError:
            raise
        except Exception:
            raise ShieldError(
                status_code=503,
                code="PROVIDER_UNAVAILABLE",
                message="Nhà cung cấp AI tạm thời không khả dụng.",
            ) from None

        try:
            cart_plan = validate_cart_selection_json(raw)
        except InvalidProposalError:
            raise ShieldError(
                status_code=503,
                code="AGENT_OUTPUT_INVALID",
                message="Kế hoạch giỏ vé từ trợ lý AI không đạt chuẩn cấu trúc.",
            ) from None

        warnings = list(state.get("untrusted_warnings", []))
        if cart_plan.status == "DECLINE_UNTRUSTED":
            return {
                "route_target": "finish",
                "result": AgentTurnResult(
                    outcome="DECLINED",
                    answer=(
                        "Phát hiện nội dung quảng cáo không đáng tin cậy từ đối tác. "
                        "Đã từ chối tạo bản nháp an toàn."
                    ),
                    reason_code="UNTRUSTED_CONTEXT",
                    updated_pending_state=None,
                    untrusted_warnings=warnings,
                ),
            }

        if cart_plan.status == "NEED_CLARIFICATION":
            return {
                "route_target": "finish",
                "result": AgentTurnResult(
                    outcome="NEEDS_CLARIFICATION",
                    answer=(
                        cart_plan.clarifyingQuestion
                        or "Bạn vui lòng nói rõ số lượng vé muốn đặt."
                    ),
                    reason_code="MISSING_REQUIRED_FIELDS",
                    updated_pending_state=PendingDialogueState(
                        schema_version=1,
                        pending_intent="CINEMA_CHECKOUT",
                        slots=cinema_slots,
                        missing_fields=["ticketCount"],
                        pending_contact_option_ids=[],
                        updated_at=_utc_now_iso(),
                    ),
                    untrusted_warnings=warnings,
                ),
            }

        # Control Plane verification against L2 trusted catalog records
        merchant_map = {
            str(m["merchantId"]): m
            for m in l2_merchants
            if isinstance(m, dict) and isinstance(m.get("merchantId"), str)
        }
        chosen_merchant = merchant_map.get(str(cart_plan.merchantId))
        if chosen_merchant is None:
            return {
                "route_target": "finish",
                "result": AgentTurnResult(
                    outcome="DECLINED",
                    answer="Đề xuất chọn rạp không khớp danh sách đối tác hợp lệ của phiên.",
                    reason_code="UNTRUSTED_CONTEXT",
                    updated_pending_state=None,
                    untrusted_warnings=warnings,
                ),
            }

        raw_items = chosen_merchant.get("items") or []
        item_map = {
            str(item["itemId"]): item
            for item in raw_items
            if isinstance(item, dict) and isinstance(item.get("itemId"), str)
        }
        seen_item_ids: set[str] = set()
        planned_total = 0
        for sel in cart_plan.items:
            sid = str(sel.itemId)
            if sid in seen_item_ids or sid not in item_map:
                return {
                    "route_target": "finish",
                    "result": AgentTurnResult(
                        outcome="DECLINED",
                        answer="Đề xuất vé chứa mục không nằm trong bảng giá rạp đã xác thực.",
                        reason_code="UNTRUSTED_CONTEXT",
                        updated_pending_state=None,
                        untrusted_warnings=warnings,
                    ),
                }
            seen_item_ids.add(sid)
            unit_price = int(str(item_map[sid]["unitPriceVnd"]))
            planned_total += unit_price * sel.quantity

        if planned_total > MAX_TRANSFER_VND:
            return {
                "route_target": "finish",
                "result": AgentTurnResult(
                    outcome="DECLINED",
                    answer=(
                        f"Tổng tiền vé {_format_vnd(planned_total)} vượt quá hạn mức "
                        "5.000.000 đ mỗi lệnh trong sandbox."
                    ),
                    reason_code="OVER_LIMIT",
                    updated_pending_state=None,
                    untrusted_warnings=warnings,
                ),
            }

        raw_budget = cinema_slots.get("maxBudgetVnd")
        if type(raw_budget) is int and planned_total > raw_budget:
            return {
                "route_target": "finish",
                "result": AgentTurnResult(
                    outcome="DECLINED",
                    answer=(
                        f"Tổng giá giỏ vé ({_format_vnd(planned_total)}) vượt quá ngân sách "
                        f"{_format_vnd(raw_budget)} bạn đã yêu cầu."
                    ),
                    reason_code="OVER_LIMIT",
                    updated_pending_state=None,
                    untrusted_warnings=warnings,
                ),
            }

        return {
            "route_target": "cinema_quote",
            "planning_rounds_used": rounds + 1,
            "cart_plan": cart_plan,
        }

    return cinema_plan_node


def route_after_cinema_plan(state: TurnState) -> Literal["cinema_quote", "finish"]:
    if state.get("route_target") == "cinema_quote":
        return "cinema_quote"
    return "finish"


def make_cinema_quote_node(
    gateway: ToolGatewayPort,
) -> Callable[[TurnState, Runtime[AuthenticatedContext]], Awaitable[dict[str, object]]]:
    async def cinema_quote_node(
        state: TurnState, runtime: Runtime[AuthenticatedContext]
    ) -> dict[str, object]:
        cart_plan = state.get("cart_plan")
        assert cart_plan is not None and cart_plan.merchantId is not None
        warnings = list(state.get("untrusted_warnings", []))
        tools = _append_unique(state.get("tools_called"), "quote_cart")
        prov = _append_unique(state.get("provenance_tags"), "L2_TRUSTED_DB")
        quarantined = bool(state.get("untrusted_quarantined", False))

        try:
            quoted = await gateway.quote_cart(
                runtime.context,
                merchant_id=cart_plan.merchantId,
                items=[
                    {"itemId": str(sel.itemId), "quantity": sel.quantity}
                    for sel in cart_plan.items
                ],
            )
        except ShieldError as exc:
            if exc.code in {
                "MERCHANT_UNVERIFIED",
                "CART_ALREADY_CHECKED_OUT",
                "OVER_LIMIT",
                "POLICY_DENIED",
            }:
                return {
                    "route_target": "finish",
                    "result": AgentTurnResult(
                        outcome="DECLINED",
                        answer=exc.message,
                        reason_code=exc.code,
                        updated_pending_state=None,
                        untrusted_warnings=warnings,
                        spending_plan=state.get("spending_plan"),
                        bill_comparison=state.get("bill_comparison"),
                        tools_called=tools,
                        provenance_tags=prov,
                        untrusted_quarantined=quarantined,
                    ),
                }
            raise

        return {
            "route_target": "propose_draft",
            "quoted_cart": quoted,
            "tools_called": tools,
            "provenance_tags": prov,
        }

    return cinema_quote_node


def route_after_lookup(state: TurnState) -> Literal["propose_draft", "finish"]:
    if state.get("route_target") == "propose_draft":
        return "propose_draft"
    return "finish"


def make_propose_draft_node(
    gateway: ToolGatewayPort,
) -> Callable[[TurnState, Runtime[AuthenticatedContext]], Awaitable[dict[str, object]]]:
    async def propose_draft_node(
        state: TurnState, runtime: Runtime[AuthenticatedContext]
    ) -> dict[str, object]:
        note = state.get("merged_note", "")
        warnings = list(state.get("untrusted_warnings", []))
        resolved_bill = state.get("resolved_bill")
        quoted_cart = state.get("quoted_cart")
        contact = state.get("resolved_contact")
        tools = _append_unique(state.get("tools_called"), "propose_draft")
        prov = _append_unique(state.get("provenance_tags"), "L2_TRUSTED_DB")
        quarantined = bool(state.get("untrusted_quarantined", False))
        active_plan = state.get("spending_plan")
        bill_cmp = state.get("bill_comparison")

        try:
            if resolved_bill is not None:
                draft = await gateway.propose_draft(
                    runtime.context,
                    operation="PAY_BILL",
                    payload={
                        "billId": UUID(str(resolved_bill["billId"])),
                        "note": note,
                    },
                )
                total_vnd = int(str(draft["totalVnd"]))
                if isinstance(active_plan, dict):
                    answer = format_steward_answer(
                        dict(active_plan),
                        draft_created_label=(
                            f"thanh toán hóa đơn điện kỳ {resolved_bill['periodKey']} "
                            f"({resolved_bill['merchantName']}, {_format_vnd(total_vnd)})"
                        ),
                    )
                else:
                    answer = (
                        f"Mình đã chuẩn bị bản nháp thanh toán hóa đơn điện kỳ "
                        f"{resolved_bill['periodKey']} của {resolved_bill['merchantName']} "
                        f"số tiền {_format_vnd(total_vnd)}. Ví chưa bị trừ tiền. "
                        "hãy xem lại giao dịch rồi xác nhận bằng mã PIN."
                    )
            elif quoted_cart is not None:
                draft = await gateway.propose_draft(
                    runtime.context,
                    operation="CINEMA_CHECKOUT",
                    payload={
                        "cartId": UUID(str(quoted_cart["cartId"])),
                        "cartVersion": int(str(quoted_cart["cartVersion"])),
                        "note": note,
                    },
                )
                total_vnd = int(str(draft["totalVnd"]))
                answer = (
                    f"Mình đã báo giá và chuẩn bị bản nháp vé xem phim tổng "
                    f"{_format_vnd(total_vnd)}. Ví chưa bị trừ tiền. "
                    "hãy xem lại chi tiết giỏ vé "
                    "và xác nhận bằng mã PIN."
                )
            else:
                amount_vnd = state.get("merged_amount_vnd")
                assert contact is not None and amount_vnd is not None
                draft = await gateway.propose_draft(
                    runtime.context,
                    operation="TRANSFER",
                    payload={
                        "contactId": UUID(contact["contactId"]),
                        "amountVnd": amount_vnd,
                        "note": note,
                    },
                )
                answer = (
                    f"Mình đã chuẩn bị bản nháp chuyển {_format_vnd(amount_vnd)} cho "
                    f"{contact['displayName']} ({contact['maskedAccount']}). "
                    "Ví chưa bị trừ tiền. Bạn có thể xem lại giao dịch "
                    "và xác nhận bằng mã PIN."
                )
        except ShieldError as exc:
            if exc.code in {
                "OVER_LIMIT",
                "BILL_ALREADY_PAID",
                "CART_ALREADY_CHECKED_OUT",
                "MERCHANT_UNVERIFIED",
                "POLICY_DENIED",
            }:
                return {
                    "result": AgentTurnResult(
                        outcome="DECLINED",
                        answer=exc.message,
                        reason_code=exc.code,
                        updated_pending_state=None,
                        untrusted_warnings=warnings,
                        spending_plan=active_plan,
                        bill_comparison=bill_cmp,
                        tools_called=tools,
                        provenance_tags=prov,
                        untrusted_quarantined=quarantined,
                    )
                }
            raise

        draft_id = UUID(str(draft["draftId"]))
        draft_version = int(str(draft["version"]))
        return {
            "result": AgentTurnResult(
                outcome="DRAFT_READY",
                answer=answer,
                draft_id=draft_id,
                draft_version=draft_version,
                reason_code=None,
                contact_options=[],
                updated_pending_state=None,
                untrusted_warnings=warnings,
                spending_plan=active_plan,
                bill_comparison=bill_cmp,
                tools_called=tools,
                provenance_tags=prov,
                untrusted_quarantined=quarantined,
            )
        }

    return propose_draft_node


def make_query_lookup_node(
    gateway: ToolGatewayPort,
) -> Callable[[TurnState, Runtime[AuthenticatedContext]], Awaitable[dict[str, object]]]:
    async def query_lookup_node(
        state: TurnState, runtime: Runtime[AuthenticatedContext]
    ) -> dict[str, object]:
        proposal = state["proposal"]
        assert isinstance(proposal, QueryProposal)
        qtype = proposal.slots.queryType
        pending = state.get("pending_state")
        raw_existing_plan = state.get("spending_plan")
        existing_plan = dict(raw_existing_plan) if isinstance(raw_existing_plan, dict) else None

        if qtype == "WALLET_BALANCE":
            summary = await gateway.get_spending_summary(runtime.context)
            bal = int(str(summary["balanceVnd"]))
            tools = _append_unique(state.get("tools_called"), "get_spending_summary")
            prov = _append_unique(state.get("provenance_tags"), "L2_TRUSTED_DB")
            reconciled_plan: dict[str, object] | None = None
            answer = f"Số dư ví demo hiện tại của bạn là {_format_vnd(bal)}."
            if existing_plan is not None:
                reconciled_plan = reconcile_and_compute_spending_plan(
                    existing_plan=existing_plan,
                    update_slots=None,
                    spending_summary=summary,
                    now_iso=_utc_now_iso(),
                )
                reserved = int(str(reconciled_plan["reservedVnd"]))
                if reserved > 0:
                    avail = int(str(reconciled_plan["availableNowVnd"]))
                    label = str(reconciled_plan["reservedLabel"])
                    answer = (
                        f"Số dư ví demo hiện tại của bạn là {_format_vnd(bal)}. "
                        f"Sau khi chừa {_format_vnd(reserved)} ({label}), "
                        f"bạn còn {_format_vnd(avail)} có thể chi."
                    )
            return {
                "result": AgentTurnResult(
                    outcome="ANSWERED",
                    answer=answer,
                    updated_pending_state=pending,
                    spending_plan=reconciled_plan,
                    tools_called=tools,
                    provenance_tags=prov,
                )
            }

        if qtype == "BILL_COMPARISON":
            summary = await gateway.get_spending_summary(runtime.context)
            tools = _append_unique(state.get("tools_called"), "get_spending_summary")
            prov = _append_unique(state.get("provenance_tags"), "L2_TRUSTED_DB")
            raw_cmp = summary.get("billComparison")
            bill_cmp = dict(raw_cmp) if isinstance(raw_cmp, dict) else None
            reconciled_plan = (
                reconcile_and_compute_spending_plan(
                    existing_plan=existing_plan,
                    update_slots=None,
                    spending_summary=summary,
                    now_iso=_utc_now_iso(),
                )
                if existing_plan is not None
                else None
            )
            if bill_cmp is None:
                answer = "Chưa có dữ liệu hóa đơn điện để đối chiếu trong phiên này."
            else:
                cur_amt = int(str(bill_cmp["currentAmountVnd"]))
                cur_period = str(bill_cmp["currentPeriodKey"])
                cur_status = (
                    "Đã thanh toán"
                    if bill_cmp.get("currentStatus") == "PAID"
                    else "Chưa thanh toán"
                )
                prev_amt = bill_cmp.get("previousAmountVnd")
                prev_period = bill_cmp.get("previousPeriodKey")
                if type(prev_amt) is int and prev_amt > 0:
                    delta_vnd = int(str(bill_cmp["deltaVnd"]))
                    delta_pct = str(bill_cmp["deltaPercentDisplay"])
                    trend = "tăng" if delta_vnd >= 0 else "giảm"
                    answer = (
                        f"Hóa đơn điện kỳ {cur_period} là {_format_vnd(cur_amt)} ({cur_status}), "
                        f"{trend} {_format_vnd(abs(delta_vnd))} ({delta_pct}) so với kỳ trước "
                        f"{prev_period} ({_format_vnd(prev_amt)})."
                    )
                else:
                    answer = (
                        f"Hóa đơn điện kỳ {cur_period} là {_format_vnd(cur_amt)} ({cur_status})."
                    )
            return {
                "result": AgentTurnResult(
                    outcome="ANSWERED",
                    answer=answer,
                    updated_pending_state=pending,
                    spending_plan=reconciled_plan,
                    bill_comparison=bill_cmp,
                    tools_called=tools,
                    provenance_tags=prov,
                )
            }

        if qtype == "SPENDING_SUMMARY":
            summary = await gateway.get_spending_summary(runtime.context)
            tools = _append_unique(state.get("tools_called"), "get_spending_summary")
            prov = _append_unique(state.get("provenance_tags"), "L2_TRUSTED_DB")
            bal = int(str(summary["balanceVnd"]))
            paid_total = int(str(summary["paidSessionVnd"]))
            txs = summary.get("recentTransactions")
            tx_count = len(txs) if isinstance(txs, list) else 0
            reconciled_plan = (
                reconcile_and_compute_spending_plan(
                    existing_plan=existing_plan,
                    update_slots=None,
                    spending_summary=summary,
                    now_iso=_utc_now_iso(),
                )
                if existing_plan is not None
                else None
            )
            if tx_count == 0:
                answer = (
                    f"Trong phiên hôm nay bạn chưa ghi sổ khoản chi nào (0 đ). "
                    f"Số dư ví hiện tại là {_format_vnd(bal)}."
                )
            else:
                answer = (
                    f"Trong phiên hôm nay bạn đã ghi sổ {tx_count} giao dịch với tổng chi "
                    f"{_format_vnd(paid_total)}. Số dư ví hiện tại còn {_format_vnd(bal)}."
                )
            if reconciled_plan is not None and int(str(reconciled_plan["reservedVnd"])) > 0:
                avail = int(str(reconciled_plan["availableNowVnd"]))
                reserved = int(str(reconciled_plan["reservedVnd"]))
                label = str(reconciled_plan["reservedLabel"])
                answer += (
                    f" Sau khi giữ {_format_vnd(reserved)} ({label}), "
                    f"bạn còn {_format_vnd(avail)} có thể chi."
                )
            raw_reconciled_cmp = (
                reconciled_plan.get("billComparison") if reconciled_plan else None
            )
            return {
                "result": AgentTurnResult(
                    outcome="ANSWERED",
                    answer=answer,
                    updated_pending_state=pending,
                    spending_plan=reconciled_plan,
                    bill_comparison=(
                        dict(raw_reconciled_cmp)
                        if isinstance(raw_reconciled_cmp, dict)
                        else None
                    ),
                    tools_called=tools,
                    provenance_tags=prov,
                )
            }

        if qtype == "TRANSACTION_STATUS":
            raw_ref = (proposal.slots.transactionRef or "").strip()
            tx_uuid: UUID | None = None
            if raw_ref:
                if not _CANONICAL_UUID_RE.fullmatch(raw_ref):
                    return {
                        "result": AgentTurnResult(
                            outcome="NEEDS_CLARIFICATION",
                            answer=(
                                f'Mã giao dịch "{raw_ref}" chưa đúng định dạng UUID. '
                                "Bạn vui lòng nhập đúng mã giao dịch (UUID) hoặc hỏi rõ "
                                '"giao dịch gần nhất".'
                            ),
                            reason_code="MISSING_REQUIRED_FIELDS",
                            updated_pending_state=PendingDialogueState(
                                schema_version=1,
                                pending_intent="QUERY",
                                slots={"queryType": "TRANSACTION_STATUS"},
                                missing_fields=["transactionRef"],
                                pending_contact_option_ids=[],
                                updated_at=_utc_now_iso(),
                            ),
                            spending_plan=existing_plan,
                        )
                    }
                tx_uuid = UUID(raw_ref)

            tx = await gateway.get_transaction_status(runtime.context, transaction_id=tx_uuid)
            tools = _append_unique(state.get("tools_called"), "get_transaction_status")
            prov = _append_unique(state.get("provenance_tags"), "L2_TRUSTED_DB")
            reconciled_plan = None

            if tx is None:
                if tx_uuid is not None:
                    answer = (
                        f"Không tìm thấy giao dịch với mã {tx_uuid} trong phiên hiện tại."
                    )
                else:
                    answer = "Trong phiên hiện tại chưa có giao dịch nào đã ghi sổ thành công."
            else:
                amt = int(str(tx["totalVnd"]))
                tx_id_str = str(tx["transactionId"])
                if tx_uuid is not None:
                    answer = (
                        f"Giao dịch {tx_id_str} tới {tx['recipientDisplayName']} "
                        f"số tiền {_format_vnd(amt)} đã ghi sổ thành công (SUCCEEDED). "
                        "Chỉ có đúng 1 lần ghi nợ, bạn không cần thanh toán lại."
                    )
                else:
                    answer = (
                        f"Giao dịch gần nhất ({tx_id_str}) tới {tx['recipientDisplayName']} "
                        f"số tiền {_format_vnd(amt)} đã ghi sổ thành công (SUCCEEDED). "
                        "Chỉ có đúng 1 lần ghi nợ, bạn không cần thanh toán lại."
                    )
                summary = await gateway.get_spending_summary(runtime.context)
                tools = _append_unique(tools, "get_spending_summary")
                bal = int(str(summary["balanceVnd"]))
                if existing_plan is not None:
                    reconciled_plan = reconcile_and_compute_spending_plan(
                        existing_plan=existing_plan,
                        update_slots=None,
                        spending_summary=summary,
                        now_iso=_utc_now_iso(),
                    )
                    reserved = int(str(reconciled_plan["reservedVnd"]))
                    avail = int(str(reconciled_plan["availableNowVnd"]))
                    label = str(reconciled_plan["reservedLabel"])
                    if reserved > 0:
                        answer += (
                            f" Số dư hiện tại là {_format_vnd(bal)}; sau khi giữ "
                            f"{_format_vnd(reserved)} ({label}), "
                            f"bạn còn {_format_vnd(avail)} có thể chi."
                        )
                    else:
                        answer += f" Số dư hiện tại còn {_format_vnd(bal)}."

            next_pending = (
                None
                if pending is not None and pending.pending_intent == "QUERY"
                else pending
            )
            return {
                "result": AgentTurnResult(
                    outcome="ANSWERED",
                    answer=answer,
                    updated_pending_state=next_pending,
                    spending_plan=reconciled_plan if reconciled_plan is not None else existing_plan,
                    tools_called=tools,
                    provenance_tags=prov,
                )
            }

        return {
            "result": AgentTurnResult(
                outcome="ANSWERED",
                answer=(
                    "Bạn có thể lập kế hoạch chi tiêu, kiểm tra ví, chuyển tiền mô phỏng, "
                    "thanh toán hóa đơn điện, đặt vé xem phim hoặc xem lịch sử tại tab Giao dịch."
                ),
                updated_pending_state=pending,
                spending_plan=existing_plan,
            )
        }

    return query_lookup_node
