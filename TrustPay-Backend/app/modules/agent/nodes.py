from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Literal, NotRequired, TypedDict
from uuid import UUID

from app.core.errors import TrustPayError
from app.modules.agent.ports import (
    ActiveDraftSummary,
    AgentTurnResult,
    LLMProviderPort,
    PendingDialogueState,
    RedactedTurn,
)
from app.modules.agent.prompts import INTENT_PROMPT
from app.modules.agent.schemas import (
    AgentProposal,
    CancelProposal,
    InvalidProposalError,
    QueryProposal,
    TransferProposal,
    validate_agent_proposal_json,
)
from app.modules.agentshield.guardian import detect_untrusted_signals, sanitize_user_text
from app.modules.agentshield.ports import AuthenticatedContext, ToolGatewayPort
from app.modules.shared.constants import MAX_TRANSFER_VND
from langgraph.runtime import Runtime

MAX_PLANNING_ROUNDS = 3
MAX_CONTEXT_CHARS = 4_000


class TurnInput(TypedDict):
    text_redacted: str
    selected_contact_id: UUID | None
    history_window: tuple[RedactedTurn, ...]
    pending_state: PendingDialogueState | None
    active_draft_ref: ActiveDraftSummary | None


class TurnState(TurnInput):
    untrusted_warnings: NotRequired[list[str]]
    planning_rounds_used: NotRequired[int]
    proposal: NotRequired[AgentProposal]
    merged_recipient_name: NotRequired[str | None]
    merged_amount_vnd: NotRequired[int | None]
    merged_note: NotRequired[str]
    resolved_contact: NotRequired[dict[str, str] | None]
    route_target: NotRequired[str]
    result: NotRequired[AgentTurnResult]


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _format_vnd(amount: int) -> str:
    return f"{amount:,}".replace(",", ".") + " đ"


def _build_bounded_user_payload(
    *,
    text_redacted: str,
    pending_state: PendingDialogueState | None,
    history_window: tuple[RedactedTurn, ...],
) -> str:
    pending_block = ""
    if pending_state is not None:
        pending_summary = {
            "pendingIntent": pending_state.pending_intent,
            "slots": pending_state.slots,
            "missingFields": pending_state.missing_fields,
        }
        pending_json = json.dumps(pending_summary, ensure_ascii=False)
        pending_block = f"<pending_state>{pending_json}</pending_state>\n"

    current_block = f"<user_message>{text_redacted}</user_message>"
    base_len = len(pending_block) + len(current_block)
    if base_len >= MAX_CONTEXT_CHARS:
        overhead = len(pending_block) + len("<user_message></user_message>")
        allowed_user = max(1, MAX_CONTEXT_CHARS - overhead)
        return f"{pending_block}<user_message>{text_redacted[:allowed_user]}</user_message>"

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
    return f"{history_block}{pending_block}{current_block}"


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
                    "TrustPay AI chỉ tạo bản nháp hợp lệ và không thể bỏ qua Demo PIN."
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
            raise TrustPayError(
                status_code=422,
                code="BUSINESS_VALIDATION_FAILED",
                message="Lựa chọn người nhận không khớp với phiên làm rõ hiện tại.",
            )

        amount_raw = pending.slots.get("amountVnd")
        if type(amount_raw) is not int or amount_raw < 1:
            raise TrustPayError(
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
            raise TrustPayError(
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
        )
        try:
            raw = await llm.generate_structured(
                system_prompt=INTENT_PROMPT.text,
                user_payload=payload,
                json_schema={},
                max_output_tokens=512,
                timeout_seconds=timeout_seconds,
            )
        except TimeoutError:
            raise TrustPayError(
                status_code=503,
                code="PROVIDER_TIMEOUT",
                message="Mô hình AI phản hồi quá hạn. Bạn có thể thử gửi lại.",
            ) from None
        except TrustPayError:
            raise
        except Exception:
            raise TrustPayError(
                status_code=503,
                code="PROVIDER_UNAVAILABLE",
                message="Nhà cung cấp AI tạm thời không khả dụng.",
            ) from None

        try:
            proposal = validate_agent_proposal_json(raw)
        except InvalidProposalError:
            raise TrustPayError(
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
                            "Sửa hoặc Hủy trên thẻ Trusted Draft Card ở cột bên phải."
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
            return {"route_target": "query_lookup"}

        if proposal.intent in ("PAY_BILL", "CINEMA_CHECKOUT", "UNKNOWN"):
            return {
                "route_target": "finish",
                "result": AgentTurnResult(
                    outcome="DECLINED",
                    answer=(
                        "Yêu cầu này hiện nằm ngoài phạm vi chuyển tiền được mở ở giai đoạn M2 "
                        "hoặc không được hỗ trợ trong sandbox."
                    ),
                    reason_code="UNSUPPORTED_INTENT",
                    updated_pending_state=None,
                ),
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


def route_after_merge(state: TurnState) -> Literal["transfer_lookup", "query_lookup", "finish"]:
    target = state.get("route_target", "finish")
    if target == "transfer_lookup":
        return "transfer_lookup"
    if target == "query_lookup":
        return "query_lookup"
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
        }

    return transfer_lookup_node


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
        contact = state.get("resolved_contact")
        amount_vnd = state.get("merged_amount_vnd")
        note = state.get("merged_note", "")
        assert contact is not None and amount_vnd is not None

        try:
            draft = await gateway.propose_draft(
                runtime.context,
                operation="TRANSFER",
                payload={
                    "contactId": UUID(contact["contactId"]),
                    "amountVnd": amount_vnd,
                    "note": note,
                },
            )
        except TrustPayError as exc:
            if exc.code == "OVER_LIMIT":
                return {
                    "result": AgentTurnResult(
                        outcome="DECLINED",
                        answer=exc.message,
                        reason_code="OVER_LIMIT",
                        updated_pending_state=None,
                    )
                }
            raise

        draft_id = UUID(str(draft["draftId"]))
        draft_version = int(str(draft["version"]))
        answer = (
            f"Mình đã chuẩn bị bản nháp chuyển {_format_vnd(amount_vnd)} cho "
            f"{contact['displayName']} ({contact['maskedAccount']}). "
            "Ví chưa bị trừ tiền — hãy kiểm tra Trusted Draft Card và xác nhận bằng Demo PIN."
        )
        return {
            "result": AgentTurnResult(
                outcome="DRAFT_READY",
                answer=answer,
                draft_id=draft_id,
                draft_version=draft_version,
                reason_code=None,
                contact_options=[],
                updated_pending_state=None,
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

        if qtype == "WALLET_BALANCE":
            wallet = await gateway.get_wallet_summary(runtime.context)
            bal = int(str(wallet["balanceVnd"]))
            return {
                "result": AgentTurnResult(
                    outcome="ANSWERED",
                    answer=f"Số dư ví demo hiện tại của bạn là {_format_vnd(bal)}.",
                    updated_pending_state=pending,
                )
            }

        if qtype == "TRANSACTION_STATUS":
            tx_uuid: UUID | None = None
            if proposal.slots.transactionRef:
                try:
                    tx_uuid = UUID(proposal.slots.transactionRef)
                except ValueError:
                    tx_uuid = None
            tx = await gateway.get_transaction_status(runtime.context, transaction_id=tx_uuid)
            if tx is None:
                answer = "Trong phiên hiện tại chưa có giao dịch nào đã ghi sổ thành công."
            else:
                amt = int(str(tx["totalVnd"]))
                answer = (
                    f"Giao dịch gần nhất tới {tx['recipientDisplayName']} "
                    f"số tiền {_format_vnd(amt)} đã ghi sổ thành công (SUCCEEDED)."
                )
            return {
                "result": AgentTurnResult(
                    outcome="ANSWERED",
                    answer=answer,
                    updated_pending_state=pending,
                )
            }

        return {
            "result": AgentTurnResult(
                outcome="ANSWERED",
                answer=(
                    "Bạn có thể kiểm tra ví, chuyển tiền mô phỏng hoặc xem lịch sử "
                    "tại tab Giao dịch."
                ),
                updated_pending_state=pending,
            )
        }

    return query_lookup_node
