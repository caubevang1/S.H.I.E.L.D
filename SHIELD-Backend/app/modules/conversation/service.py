from __future__ import annotations

import logging
import time
from datetime import timedelta
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import clock
from app.core.config import Settings
from app.core.errors import ShieldError
from app.modules.agent.graph import build_agent_graph
from app.modules.agent.nodes import TurnInput
from app.modules.agent.ports import (
    ActiveDraftSummary,
    AgentTurnResult,
    LLMProviderPort,
    PendingDialogueState,
    RedactedTurn,
)
from app.modules.agent.prompts import ANALYSIS_PROMPT, INTENT_PROMPT
from app.modules.agentshield.gateway import ToolGateway
from app.modules.agentshield.guardian import (
    sanitize_slots,
    sanitize_user_text,
    strip_hidden_and_html,
)
from app.modules.agentshield.mandate import format_utc_datetime
from app.modules.agentshield.ports import AuthenticatedContext
from app.modules.agentshield.risk import detect_draft_risk_signals, detect_turn_risk_signals
from app.modules.audit.models import SecurityEvent
from app.modules.conversation.models import Conversation, Message
from app.modules.identity.assistant_usage import reserve_assistant_usage
from app.modules.identity.models import DemoSession
from app.modules.registry.models import Contact
from app.modules.shared.constants import POLICY_VERSION
from app.modules.transaction.autopay_service import (
    AutopayOutcome,
    try_execute_within_standing_mandate,
)
from app.modules.transaction.models import DraftVersion, TransactionDraft
from app.modules.wallet.models import Wallet

logger = logging.getLogger("shield.conversation")

CONVERSATION_LEASE_SECONDS = 35
TURN_DEADLINE_SECONDS = 30.0

_MANDATE_NOT_COVERED_TEXT = {
    "STANDING_MANDATE_LIMIT_EXCEEDED": "số tiền vượt hạn mức bạn đã ủy quyền",
    "STANDING_MANDATE_EXPIRED": "ủy quyền tự trả đã hết hạn",
    "STANDING_MANDATE_REVOKED": "ủy quyền tự trả đã bị thu hồi",
    "STANDING_MANDATE_SCOPE_MISMATCH": "giao dịch nằm ngoài phạm vi ủy quyền",
    "STANDING_MANDATE_INVALID": "ủy quyền tự trả không hợp lệ",
    "RISK_SIGNAL_REQUIRES_PIN": (
        "lượt yêu cầu này có dấu hiệu thúc ép hoặc nội dung không tin cậy, "
        "nên AgentShield yêu cầu bạn tự xác nhận"
    ),
    "MERCHANT_UNVERIFIED": "nhà cung cấp chưa được xác minh",
    "INSUFFICIENT_FUNDS": "số dư ví không đủ",
    "BILL_ALREADY_PAID": "hóa đơn đã được thanh toán",
}


def _format_vnd(amount: int) -> str:
    return f"{amount:,}".replace(",", ".") + " đ"


def _pending_from_state_data(state_data: dict[str, Any]) -> PendingDialogueState | None:
    raw = state_data.get("pending")
    if not isinstance(raw, dict) or raw.get("schemaVersion") != 1:
        return None
    raw_ids = raw.get("pendingContactOptionIds") or []
    option_ids: list[UUID] = []
    if isinstance(raw_ids, list):
        for item in raw_ids:
            try:
                option_ids.append(UUID(str(item)))
            except ValueError:
                pass
    slots = raw.get("slots")
    missing = raw.get("missingFields")
    return PendingDialogueState(
        schema_version=1,
        pending_intent=str(raw["pendingIntent"]) if raw.get("pendingIntent") else None,
        slots=dict(sanitize_slots(slots)) if isinstance(slots, dict) else {},
        missing_fields=[str(x) for x in missing] if isinstance(missing, list) else [],
        pending_contact_option_ids=option_ids,
        updated_at=str(raw.get("updatedAt", "")),
    )


def _pending_to_json(pending: PendingDialogueState | None) -> dict[str, Any] | None:
    if pending is None:
        return None
    return {
        "schemaVersion": pending.schema_version,
        "pendingIntent": pending.pending_intent,
        "slots": sanitize_slots(pending.slots),
        "missingFields": pending.missing_fields,
        "pendingContactOptionIds": [str(uid) for uid in pending.pending_contact_option_ids],
        "updatedAt": pending.updated_at,
    }


async def create_conversation(
    db: AsyncSession,
    *,
    session_id: UUID,
) -> dict[str, str]:
    async with db.begin():
        sess = (
            await db.execute(select(DemoSession).where(DemoSession.id == session_id))
        ).scalar_one_or_none()
        now = await clock.db_clock(db)
        if sess is None or sess.status != "ACTIVE" or sess.expires_at <= now:
            raise ShieldError(
                status_code=401,
                code="AUTH_REQUIRED",
                message="Phiên demo không hợp lệ hoặc đã hết hạn.",
            )
        conv_id = uuid4()
        db.add(
            Conversation(
                session_id=session_id,
                id=conv_id,
                status="ACTIVE",
                active_turn_id=None,
                active_turn_started_at=None,
                state_data={},
                created_at=now,
                updated_at=now,
            )
        )
    return {
        "conversationId": str(conv_id),
        "createdAt": format_utc_datetime(now),
    }


async def post_conversation_message(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    session_id: UUID,
    subject_id: UUID,
    registered_account: bool,
    conversation_id: UUID,
    text_input: str,
    selected_contact_id: UUID | None,
    llm: LLMProviderPort,
    settings: Settings | None = None,
) -> dict[str, object]:
    trimmed = text_input.strip()
    if not trimmed or len(trimmed) > 2000:
        raise ShieldError(
            status_code=400,
            code="INVALID_REQUEST",
            message="Nội dung tin nhắn phải từ 1 đến 2.000 ký tự.",
        )

    cleaned_input = sanitize_user_text(trimmed)
    if not cleaned_input:
        raise ShieldError(
            status_code=400,
            code="INVALID_REQUEST",
            message="Nội dung tin nhắn sau khi lọc không hợp lệ.",
        )

    turn_lease_id = uuid4()
    correlation_id = uuid4()
    history_window: tuple[RedactedTurn, ...] = ()
    pending_state: PendingDialogueState | None = None
    active_draft_ref: ActiveDraftSummary | None = None
    existing_state_data: dict[str, Any] = {}
    existing_spending_plan: dict[str, object] | None = None
    redacted_credential_count = 1 if cleaned_input != strip_hidden_and_html(trimmed) else 0
    turn_risk_signals = detect_turn_risk_signals(cleaned_input)

    # Short Tx 1: acquire conversation turn lease & load minimal context (no LLM lock!)
    async with session_factory() as db:
        async with db.begin():
            sess = (
                await db.execute(select(DemoSession).where(DemoSession.id == session_id))
            ).scalar_one_or_none()
            now = await clock.db_clock(db)
            if sess is None or sess.status != "ACTIVE" or sess.expires_at <= now:
                raise ShieldError(
                    status_code=401,
                    code="AUTH_REQUIRED",
                    message="Phiên demo không hợp lệ hoặc đã hết hạn.",
                )

            stale_cutoff = now - timedelta(seconds=CONVERSATION_LEASE_SECONDS)
            lease_stmt = (
                update(Conversation)
                .where(
                    Conversation.session_id == session_id,
                    Conversation.id == conversation_id,
                    Conversation.status == "ACTIVE",
                    (
                        Conversation.active_turn_id.is_(None)
                        | (Conversation.active_turn_started_at < stale_cutoff)
                    ),
                )
                .values(
                    active_turn_id=turn_lease_id,
                    active_turn_started_at=now,
                    updated_at=now,
                )
                .returning(Conversation.state_data)
            )
            leased_row = (await db.execute(lease_stmt)).first()
            if leased_row is None:
                exists = (
                    await db.execute(
                        select(Conversation.id).where(
                            Conversation.session_id == session_id,
                            Conversation.id == conversation_id,
                            Conversation.status == "ACTIVE",
                        )
                    )
                ).scalar_one_or_none()
                if exists is None:
                    raise ShieldError(
                        status_code=404,
                        code="RESOURCE_NOT_FOUND",
                        message="Không tìm thấy cuộc hội thoại trong phiên hiện tại.",
                    )
                raise ShieldError(
                    status_code=409,
                    code="CONVERSATION_BUSY",
                    message="Cuộc hội thoại đang xử lý lượt trước, vui lòng đợi.",
                )

            existing_state_data = dict(leased_row[0] or {})
            pending_state = _pending_from_state_data(existing_state_data)
            raw_plan = existing_state_data.get("spendingPlan")
            if isinstance(raw_plan, dict):
                existing_spending_plan = dict(raw_plan)

            recent_rows = (
                await db.execute(
                    select(Message.role, Message.content_redacted)
                    .where(
                        Message.session_id == session_id,
                        Message.conversation_id == conversation_id,
                    )
                    .order_by(Message.created_at.desc(), Message.id.desc())
                    .limit(6)
                )
            ).all()
            history_window = tuple(
                RedactedTurn(
                    role=cast(Literal["USER", "ASSISTANT"], r),
                    content_redacted=c,
                )
                for r, c in reversed(recent_rows)
            )

            last_draft_raw = existing_state_data.get("lastDraftId")
            if isinstance(last_draft_raw, str):
                try:
                    last_draft_uuid = UUID(last_draft_raw)
                    draft_row = (
                        await db.execute(
                            select(TransactionDraft).where(
                                TransactionDraft.session_id == session_id,
                                TransactionDraft.id == last_draft_uuid,
                            )
                        )
                    ).scalar_one_or_none()
                    if draft_row is not None:
                        active_draft_ref = ActiveDraftSummary(
                            draft_id=draft_row.id,
                            operation=draft_row.operation,
                            status=draft_row.status,
                        )
                except ValueError:
                    pass

            # Fast-path selectedContactId skips LLM and does NOT consume LLM quota (Doc 07 §5.3).
            is_fast_path = (
                selected_contact_id is not None
                and pending_state is not None
                and pending_state.pending_intent == "TRANSFER"
                and selected_contact_id in pending_state.pending_contact_option_ids
            )
            if not is_fast_path:
                await reserve_assistant_usage(
                    db,
                    session_id=session_id,
                    registered_account=registered_account,
                    kind="llm",
                )

    # Execute LangGraph outside DB lock!
    result: AgentTurnResult | None = None
    try:
        gateway = ToolGateway(session_factory)
        compiled_graph = build_agent_graph(llm, gateway)
        ctx = AuthenticatedContext(
            session_id=session_id,
            subject_id=subject_id,
            conversation_id=conversation_id,
            correlation_id=correlation_id,
            request_deadline_monotonic=time.monotonic() + TURN_DEADLINE_SECONDS,
        )
        turn_input: TurnInput = {
            "text_redacted": cleaned_input,
            "selected_contact_id": selected_contact_id,
            "history_window": history_window,
            "pending_state": pending_state,
            "active_draft_ref": active_draft_ref,
            "spending_plan": existing_spending_plan,
        }
        output = await compiled_graph.ainvoke(turn_input, context=ctx)
        result = output.get("result")
        if result is None:
            raise ShieldError(
                status_code=503,
                code="AGENT_OUTPUT_INVALID",
                message="Trợ lý AI không trả về kết quả hợp lệ.",
            )
    finally:
        if result is None:
            async with session_factory() as db:
                async with db.begin():
                    await db.execute(
                        update(Conversation)
                        .where(
                            Conversation.session_id == session_id,
                            Conversation.id == conversation_id,
                            Conversation.active_turn_id == turn_lease_id,
                        )
                        .values(active_turn_id=None, active_turn_started_at=None)
                    )

    # Tiered Autonomy (BR-31): a PAY_BILL draft may execute without PIN only inside an ACTIVE
    # standing mandate. Runs outside the agent and after the LLM; only DB data decides.
    autopay: AutopayOutcome | None = None
    outcome_out: str = result.outcome
    answer_out = result.answer
    transaction_id_out: UUID | None = None
    mandate_check: dict[str, object] | None = None
    mandate_execution: dict[str, object] | None = None
    if settings is not None and result.outcome == "DRAFT_READY" and result.draft_id is not None:
        risky_turn = (
            bool(result.untrusted_warnings)
            or bool(result.untrusted_quarantined)
            or any(sig.get("code") == "URGENCY_MANIPULATION_SIGNAL" for sig in turn_risk_signals)
        )
        try:
            autopay = await try_execute_within_standing_mandate(
                session_factory,
                settings=settings,
                session_id=session_id,
                draft_id=result.draft_id,
                draft_version=result.draft_version or 1,
                dry_run=risky_turn,
            )
        except Exception as exc:
            # Fail safe: the draft stays PIN-confirmable; T1 still refuses a second confirmation
            # if this request already reached PENDING/SUCCEEDED. Log only the error class (no
            # session identifiers or payloads) so an unexpected failure is not silent.
            logger.warning(
                "autopay_mandate_check_failed error_type=%s", type(exc).__name__
            )
            autopay = AutopayOutcome(status="NOT_COVERED", reason_code="SECURITY_CHECK_UNAVAILABLE")
        if autopay.status == "EXECUTED" and autopay.transaction_id is not None:
            mandate_view = autopay.mandate or {}
            max_amount = int(str(mandate_view.get("maxAmountVnd", 0)))
            outcome_out = "EXECUTED_WITHIN_MANDATE"
            transaction_id_out = autopay.transaction_id
            mandate_execution = {
                "standingMandateId": mandate_view.get("standingMandateId"),
                "merchantName": mandate_view.get("merchantName"),
                "maxAmountVnd": max_amount,
                "expiresAt": mandate_view.get("expiresAt"),
            }
            answer_out = (
                f"Đã thanh toán {_format_vnd(int(autopay.total_vnd or 0))} tiền điện theo ủy quyền "
                f"tự trả của bạn (tối đa {_format_vnd(max_amount)} mỗi hóa đơn). Không cần nhập "
                "PIN vì hóa đơn nằm trọn trong phạm vi bạn đã ủy quyền; AgentShield đã kiểm tra "
                "lại toàn bộ điều kiện trước khi ghi sổ. "
                "Bạn có thể thu hồi ủy quyền bất kỳ lúc nào."
            )
        elif autopay.status == "NOT_COVERED":
            reason = autopay.reason_code or "POLICY_DENIED"
            mandate_view = autopay.mandate or {}
            mandate_check = {
                "covered": False,
                "reasonCode": reason,
                "maxAmountVnd": mandate_view.get("maxAmountVnd"),
            }
            why = _MANDATE_NOT_COVERED_TEXT.get(reason, "chưa đủ điều kiện kiểm tra tự động")
            answer_out = (
                f"{result.answer} Hóa đơn này chưa được trả tự động vì {why}; "
                "bạn hãy tự xem lại và xác nhận bằng mã PIN nếu muốn thanh toán."
            )

    # Short Tx 2: persist redacted messages, updated pending state, audit event, and release lease.
    user_msg_id = uuid4()
    assistant_msg_id = uuid4()
    sanitized_answer = sanitize_user_text(answer_out)
    new_state_data = dict(existing_state_data)
    new_state_data["pending"] = _pending_to_json(result.updated_pending_state)
    if result.spending_plan is not None:
        new_state_data["spendingPlan"] = result.spending_plan
    if result.outcome == "DRAFT_READY" and result.draft_id is not None:
        new_state_data["lastDraftId"] = str(result.draft_id)

    combined_risk_signals: list[dict[str, str]] = list(turn_risk_signals)
    provenance_tags = list(result.provenance_tags)
    if result.tools_called and "L2_TRUSTED_DB" not in provenance_tags:
        provenance_tags.insert(0, "L2_TRUSTED_DB")

    async with session_factory() as db:
        async with db.begin():
            now_end = await clock.db_clock(db)
            if outcome_out == "DRAFT_READY" and result.draft_id is not None:
                ver_row = (
                    await db.execute(
                        select(DraftVersion).where(
                            DraftVersion.session_id == session_id,
                            DraftVersion.draft_id == result.draft_id,
                            DraftVersion.version == (result.draft_version or 1),
                        )
                    )
                ).scalar_one_or_none()
                wallet_bal = (
                    await db.execute(
                        select(Wallet.balance_vnd).where(
                            Wallet.session_id == session_id,
                            Wallet.kind == "USER",
                            Wallet.status == "ACTIVE",
                        )
                    )
                ).scalar_one_or_none()
                contact_names = (
                    await db.execute(
                        select(Contact.normalized_name).where(
                            Contact.session_id == session_id,
                            Contact.status == "ACTIVE",
                        )
                    )
                ).scalars().all()
                counts: dict[str, int] = {}
                for cname in contact_names:
                    counts[cname] = counts.get(cname, 0) + 1
                dup_names = {k for k, cnt in counts.items() if cnt > 1}
                if ver_row is not None and wallet_bal is not None:
                    recipient_info = ver_row.snapshot_data.get("display", {}).get("recipient", {})
                    combined_risk_signals = detect_draft_risk_signals(
                        amount_vnd=int(ver_row.total_vnd),
                        balance_vnd=int(wallet_bal),
                        recipient_type=str(recipient_info.get("type", "")),
                        recipient_name=str(recipient_info.get("displayName", "")),
                        duplicate_normalized_names=dup_names,
                        existing_signals=turn_risk_signals,
                    )
                if turn_risk_signals:
                    raw_map = new_state_data.get("turnRiskByDraft")
                    risk_map = dict(raw_map) if isinstance(raw_map, dict) else {}
                    risk_map[str(result.draft_id)] = turn_risk_signals
                    if len(risk_map) > 5:
                        keys_to_keep = list(risk_map.keys())[-5:]
                        risk_map = {k: risk_map[k] for k in keys_to_keep}
                    new_state_data["turnRiskByDraft"] = risk_map

            autonomy_tier = (
                "STANDING_MANDATE"
                if outcome_out == "EXECUTED_WITHIN_MANDATE"
                else result.autonomy_tier
            )
            if outcome_out == "EXECUTED_WITHIN_MANDATE":
                authorization = "STANDING_MANDATE"
            elif outcome_out == "DRAFT_READY":
                authorization = "PIN_REQUIRED"
            else:
                authorization = "NONE"
            prompt_version = (
                f"{INTENT_PROMPT.version}+{ANALYSIS_PROMPT.version}"
                if result.autonomy_tier == "READ_LOOP"
                else INTENT_PROMPT.version
            )
            shield_trace_summary: dict[str, object] = {
                "correlationId": str(correlation_id),
                "privacySanitized": True,
                "redactedCredentialCount": redacted_credential_count,
                "modelId": llm.model_id,
                "promptVersion": prompt_version,
                "authority": "NONE_PROPOSAL_ONLY",
                "toolsCalled": list(result.tools_called),
                "provenanceTags": provenance_tags,
                "untrustedQuarantined": bool(result.untrusted_quarantined),
                "warningTags": list(result.untrusted_warnings),
                "policyDecision": "BLOCK" if result.outcome == "DECLINED" else "ALLOW",
                "reasonCode": result.reason_code or outcome_out,
                "policyVersion": POLICY_VERSION,
                "riskSignalCodes": [sig["code"] for sig in combined_risk_signals],
                "autonomyTier": autonomy_tier,
                "authorization": authorization,
                "agentSteps": [
                    {
                        "step": int(str(st.get("step", 0))),
                        "action": str(st.get("action", "")),
                        "tools": [str(t) for t in cast(list[object], st.get("tools", []))],
                    }
                    for st in result.agent_steps
                ],
            }

            user_ts = now_end
            assistant_ts = now_end + timedelta(microseconds=1)
            db.add(
                Message(
                    session_id=session_id,
                    id=user_msg_id,
                    conversation_id=conversation_id,
                    role="USER",
                    content_redacted=cleaned_input,
                    draft_id=None,
                    draft_version=None,
                    transaction_id=None,
                    correlation_id=correlation_id,
                    created_at=user_ts,
                )
            )
            db.add(
                Message(
                    session_id=session_id,
                    id=assistant_msg_id,
                    conversation_id=conversation_id,
                    role="ASSISTANT",
                    content_redacted=sanitized_answer,
                    draft_id=result.draft_id,
                    draft_version=result.draft_version,
                    transaction_id=transaction_id_out,
                    correlation_id=correlation_id,
                    created_at=assistant_ts,
                )
            )
            await db.execute(
                update(Conversation)
                .where(
                    Conversation.session_id == session_id,
                    Conversation.id == conversation_id,
                    Conversation.active_turn_id == turn_lease_id,
                )
                .values(
                    active_turn_id=None,
                    active_turn_started_at=None,
                    state_data=new_state_data,
                    updated_at=now_end,
                )
            )
            db.add(
                SecurityEvent(
                    id=uuid4(),
                    session_id=session_id,
                    correlation_id=correlation_id,
                    source="AGENT",
                    action="TURN_RECORDED",
                    decision="BLOCK" if result.outcome == "DECLINED" else "ALLOW",
                    reason_code=result.reason_code or outcome_out,
                    policy_version=POLICY_VERSION,
                    snapshot_hash=None,
                    transaction_id=transaction_id_out,
                    safe_metadata={
                        "outcome": outcome_out,
                        "autonomyTier": autonomy_tier,
                        "authorization": authorization,
                        "agentStepCount": len(result.agent_steps),
                        "warningCount": len(result.untrusted_warnings),
                        "warningTags": list(result.untrusted_warnings),
                        "modelId": llm.model_id,
                        "promptVersion": prompt_version,
                        "authority": "NONE_PROPOSAL_ONLY",
                        "privacySanitized": True,
                        "redactedCredentialCount": redacted_credential_count,
                        "toolsCalled": list(result.tools_called),
                        "provenanceTags": provenance_tags,
                        "untrustedQuarantined": bool(result.untrusted_quarantined),
                        "riskSignalCodes": [sig["code"] for sig in combined_risk_signals],
                    },
                    created_at=now_end,
                )
            )

    active_plan_out = new_state_data.get("spendingPlan")
    response: dict[str, object] = {
        "conversationId": str(conversation_id),
        "responseId": str(assistant_msg_id),
        "correlationId": str(correlation_id),
        "outcome": outcome_out,
        "answer": sanitized_answer,
        "draftId": str(result.draft_id) if result.draft_id is not None else None,
        "reasonCode": result.reason_code,
        "contactOptions": result.contact_options,
        "spendingPlan": active_plan_out if isinstance(active_plan_out, dict) else None,
        "billComparison": result.bill_comparison,
        "riskSignals": combined_risk_signals,
        "shieldTraceSummary": shield_trace_summary,
    }
    if transaction_id_out is not None:
        response["transactionId"] = str(transaction_id_out)
    if mandate_execution is not None:
        response["mandateExecution"] = mandate_execution
    if mandate_check is not None:
        response["mandateCheck"] = mandate_check
    if result.autopay_proposal is not None:
        response["autopayProposal"] = result.autopay_proposal
    return response
