"""Tiered Autonomy · Tier 1 — bounded read-only analysis loop (Doc 12 §12.2 Nhánh C).

The LLM chooses which *read-only* tools to call (closed allowlist below), sees only a minimal
L2 projection of their results, and finally writes an answer whose every number is a
placeholder grounded in those results (see ``grounding.py``). It can never reach a write tool,
never sees L3 merchant text, and is bounded by step, tool and deadline limits (AG-04).
"""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from app.core.errors import ShieldError
from app.modules.agent.grounding import GroundingError, format_vnd, render_grounded_answer
from app.modules.agent.nodes import TurnState
from app.modules.agent.ports import AgentTurnResult, LLMProviderPort
from app.modules.agent.prompts import ANALYSIS_PROMPT
from app.modules.agent.schemas import (
    AnalysisCallTools,
    AnalysisFinish,
    AnalysisToolCall,
    InvalidProposalError,
    get_analysis_step_json_schema,
    validate_analysis_step_json,
)
from app.modules.agent.steward import reconcile_and_compute_spending_plan
from app.modules.agentshield.ports import AuthenticatedContext, ToolGatewayPort
from langgraph.runtime import Runtime

MAX_LLM_CALLS_PER_TURN = 4
MAX_ANALYSIS_TOOL_STEPS = 2
MAX_ANALYSIS_CONTEXT_CHARS = 4_000
_MIN_SECONDS_FOR_LLM_STEP = 3.0
_DEGRADABLE_PROVIDER_CODES = frozenset({
    "PROVIDER_UNAVAILABLE",
    "PROVIDER_TIMEOUT",
    "AGENT_OUTPUT_INVALID",
})

# Closed allowlist: tool name -> projection. Write tools (quote_cart, propose_draft) and the
# L3-bearing get_catalog are intentionally absent and therefore unreachable from the loop.
READ_ONLY_ANALYSIS_TOOLS: tuple[str, ...] = (
    "get_wallet_summary",
    "get_spending_summary",
    "find_bills",
    "get_transaction_status",
    "list_autopay_mandates",
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _pick(src: object, keys: tuple[str, ...]) -> dict[str, object] | None:
    if not isinstance(src, dict):
        return None
    return {k: src.get(k) for k in keys if k in src}


def project_spending_summary(summary: dict[str, object]) -> dict[str, object]:
    """Minimal L2 projection: no wallet/bill/transaction/contact identifiers."""
    bill_keys = ("merchantName", "periodKey", "amountVnd", "status")
    raw_txs = summary.get("recentTransactions")
    txs: list[dict[str, object]] = []
    if isinstance(raw_txs, list):
        for tx in raw_txs[:5]:
            picked = _pick(tx, ("operation", "recipientDisplayName", "totalVnd", "committedAt"))
            if picked is not None:
                txs.append(picked)
    return {
        "balanceVnd": summary.get("balanceVnd"),
        "openingBalanceVnd": summary.get("openingBalanceVnd"),
        "paidSessionVnd": summary.get("paidSessionVnd"),
        "transactionCount": len(raw_txs) if isinstance(raw_txs, list) else 0,
        "currentBill": _pick(summary.get("currentBill"), bill_keys),
        "previousBill": _pick(summary.get("previousBill"), bill_keys),
        "billComparison": _pick(
            summary.get("billComparison"),
            (
                "currentPeriodKey",
                "currentAmountVnd",
                "currentStatus",
                "previousPeriodKey",
                "previousAmountVnd",
                "deltaVnd",
                "deltaPercentDisplay",
            ),
        ),
        "recentTransactions": txs,
    }


def project_spending_plan(plan: dict[str, object]) -> dict[str, object]:
    keys = (
        "reservedLabel",
        "reservedVnd",
        "availableNowVnd",
        "plannedUnpaidVnd",
        "shortfallVnd",
        "projectedRemainingVnd",
    )
    return {k: plan.get(k) for k in keys}


def _previous_period(now: datetime) -> str:
    year = now.year - 1 if now.month == 1 else now.year
    month = 12 if now.month == 1 else now.month - 1
    return f"{year:04d}-{month:02d}"


def _build_payload(
    *,
    text: str,
    records: dict[str, object],
    step: int,
    tool_steps_left: int,
    must_finish: bool,
) -> str:
    task = (
        f'<analysis_task step="{step}" tool_steps_left="{tool_steps_left}" '
        f'must_finish="{"true" if must_finish else "false"}"/>\n'
    )
    records_json = json.dumps(records, ensure_ascii=False, separators=(",", ":"))
    user_block = f"<user_message>{text}</user_message>"
    budget = MAX_ANALYSIS_CONTEXT_CHARS - len(task) - len(user_block) - 40
    if len(records_json) > budget:
        # Shrink the only unbounded-ish list first; never truncate JSON mid-structure.
        slim = json.loads(records_json)
        summary = slim.get("get_spending_summary")
        if isinstance(summary, dict) and isinstance(summary.get("recentTransactions"), list):
            summary["recentTransactions"] = summary["recentTransactions"][:2]
        records_json = json.dumps(slim, ensure_ascii=False, separators=(",", ":"))
        if len(records_json) > budget:
            records_json = "{}"
    return f"{task}<analysis_records>{records_json}</analysis_records>\n{user_block}"


def _fallback_answer(records: dict[str, object]) -> str:
    summary = records.get("get_spending_summary")
    if isinstance(summary, dict) and type(summary.get("balanceVnd")) is int:
        bal = int(str(summary["balanceVnd"]))
        paid = summary.get("paidSessionVnd")
        count = summary.get("transactionCount")
        parts = [f"Số dư ví hiện tại của bạn là {format_vnd(bal)}."]
        if type(paid) is int and type(count) is int:
            parts.append(f"Trong phiên bạn đã ghi sổ {count} giao dịch, tổng {format_vnd(paid)}.")
        cmp_ = summary.get("billComparison")
        if isinstance(cmp_, dict) and type(cmp_.get("currentAmountVnd")) is int:
            cur = int(str(cmp_["currentAmountVnd"]))
            parts.append(f"Hóa đơn điện kỳ {cmp_.get('currentPeriodKey')} là {format_vnd(cur)}.")
        plan = records.get("spending_plan")
        if isinstance(plan, dict) and type(plan.get("reservedVnd")) is int:
            reserved = int(str(plan["reservedVnd"]))
            avail = plan.get("availableNowVnd")
            if reserved > 0 and type(avail) is int:
                parts.append(
                    f"Sau khi chừa {format_vnd(reserved)} ({plan.get('reservedLabel')}), "
                    f"bạn còn {format_vnd(avail)} có thể chi."
                )
        return " ".join(parts)
    wallet = records.get("get_wallet_summary")
    if isinstance(wallet, dict) and type(wallet.get("balanceVnd")) is int:
        return f"Số dư ví hiện tại của bạn là {format_vnd(int(str(wallet['balanceVnd'])))}."
    return (
        "Mình chưa đủ dữ liệu đã xác minh để trả lời câu hỏi này. "
        "Bạn có thể hỏi cụ thể hơn về số dư, chi tiêu hoặc hóa đơn điện."
    )


def make_analysis_loop_node(
    llm: LLMProviderPort, gateway: ToolGatewayPort
) -> Callable[[TurnState, Runtime[AuthenticatedContext]], Awaitable[dict[str, object]]]:
    async def _call_tool(
        ctx: AuthenticatedContext, call: AnalysisToolCall, now: datetime
    ) -> tuple[str, object]:
        if call.tool == "get_wallet_summary":
            raw = await gateway.get_wallet_summary(ctx)
            return call.tool, {"balanceVnd": raw.get("balanceVnd"), "currency": "VND"}
        if call.tool == "get_spending_summary":
            return call.tool, project_spending_summary(await gateway.get_spending_summary(ctx))
        if call.tool == "find_bills":
            period_key = "CURRENT" if call.period == "CURRENT" else _previous_period(now)
            bills = await gateway.find_bills(ctx, bill_type="ELECTRICITY", period_key=period_key)
            key = f"find_bills_{call.period}"
            return key, [
                _pick(b, ("merchantName", "periodKey", "amountVnd", "status")) for b in bills
            ]
        if call.tool == "get_transaction_status":
            tx = await gateway.get_transaction_status(ctx, transaction_id=None)
            return call.tool, _pick(
                tx, ("operation", "status", "recipientDisplayName", "totalVnd", "committedAt")
            )
        if call.tool == "list_autopay_mandates":
            mandates = await gateway.list_autopay_mandates(ctx)
            return call.tool, [
                _pick(m, ("merchantName", "billType", "maxAmountVnd", "status", "expiresAt"))
                for m in mandates
            ]
        raise ShieldError(status_code=422, code="POLICY_DENIED", message="Tool không hợp lệ.")

    async def analysis_loop_node(
        state: TurnState, runtime: Runtime[AuthenticatedContext]
    ) -> dict[str, object]:
        ctx = runtime.context
        text = state["text_redacted"]
        rounds_used = int(state.get("planning_rounds_used", 0))
        records: dict[str, object] = {}
        tools_called = list(state.get("tools_called", []))
        agent_steps: list[dict[str, object]] = []
        raw_summary: dict[str, object] | None = None
        raw_existing_plan = state.get("spending_plan")
        existing_plan = dict(raw_existing_plan) if isinstance(raw_existing_plan, dict) else None
        reconciled_plan: dict[str, object] | None = None
        answer: str | None = None
        tool_steps_used = 0
        step = 0
        now = datetime.now(UTC)

        while rounds_used < MAX_LLM_CALLS_PER_TURN:
            remaining = ctx.request_deadline_monotonic - time.monotonic()
            if remaining < _MIN_SECONDS_FOR_LLM_STEP:
                break
            step += 1
            must_finish = (
                tool_steps_used >= MAX_ANALYSIS_TOOL_STEPS
                or rounds_used + 1 >= MAX_LLM_CALLS_PER_TURN
            )
            payload = _build_payload(
                text=text,
                records=records,
                step=step,
                tool_steps_left=MAX_ANALYSIS_TOOL_STEPS - tool_steps_used,
                must_finish=must_finish,
            )
            try:
                raw = await llm.generate_structured(
                    system_prompt=ANALYSIS_PROMPT.text,
                    user_payload=payload,
                    json_schema=get_analysis_step_json_schema(),
                    max_output_tokens=512,
                    timeout_seconds=min(20.0, max(1.0, remaining - 1.0)),
                )
            except Exception as exc:
                # The intent was already understood; a provider failure mid-loop (timeout,
                # 429 quota, invalid output) must not fail the turn. Degrade to the
                # deterministic answer built only from backend records.
                rounds_used += 1
                code = exc.code if isinstance(exc, ShieldError) else type(exc).__name__
                agent_steps.append({"step": step, "action": "PROVIDER_ERROR", "tools": []})
                if isinstance(exc, ShieldError) and code not in _DEGRADABLE_PROVIDER_CODES:
                    raise
                break
            rounds_used += 1

            try:
                decision = validate_analysis_step_json(raw)
            except InvalidProposalError:
                agent_steps.append({"step": step, "action": "INVALID_OUTPUT", "tools": []})
                break

            if isinstance(decision, AnalysisFinish):
                agent_steps.append({"step": step, "action": "FINISH", "tools": []})
                if raw_summary is not None and existing_plan is not None:
                    reconciled_plan = reconcile_and_compute_spending_plan(
                        existing_plan=existing_plan,
                        update_slots=None,
                        spending_summary=raw_summary,
                        now_iso=_utc_now_iso(),
                    )
                    records["spending_plan"] = project_spending_plan(reconciled_plan)
                try:
                    answer = render_grounded_answer(decision.answer, records)
                    agent_steps[-1]["grounded"] = True
                except GroundingError:
                    agent_steps[-1]["grounded"] = False
                break

            assert isinstance(decision, AnalysisCallTools)
            if must_finish:
                agent_steps.append({"step": step, "action": "CALL_TOOLS_REJECTED", "tools": []})
                break
            tool_steps_used += 1
            step_tools: list[str] = []
            seen: set[tuple[str, str | None]] = set()
            for call in decision.calls:
                sig = (call.tool, call.period)
                if sig in seen:
                    continue
                seen.add(sig)
                key = call.tool if call.tool != "find_bills" else f"find_bills_{call.period}"
                if key in records:
                    continue
                try:
                    if call.tool == "get_spending_summary":
                        raw_summary = await gateway.get_spending_summary(ctx)
                        records[call.tool] = project_spending_summary(raw_summary)
                    else:
                        rec_key, value = await _call_tool(ctx, call, now)
                        records[rec_key] = value
                except ShieldError as exc:
                    if exc.code == "POLICY_DENIED":
                        break
                    raise
                step_tools.append(call.tool)
                if call.tool not in tools_called:
                    tools_called.append(call.tool)
            agent_steps.append({"step": step, "action": "CALL_TOOLS", "tools": step_tools})

        if answer is None:
            if "get_spending_summary" not in records:
                try:
                    raw_summary = await gateway.get_spending_summary(ctx)
                    records["get_spending_summary"] = project_spending_summary(raw_summary)
                    if "get_spending_summary" not in tools_called:
                        tools_called.append("get_spending_summary")
                except ShieldError as exc:
                    if exc.code != "POLICY_DENIED":
                        raise
            if raw_summary is not None and existing_plan is not None and reconciled_plan is None:
                reconciled_plan = reconcile_and_compute_spending_plan(
                    existing_plan=existing_plan,
                    update_slots=None,
                    spending_summary=raw_summary,
                    now_iso=_utc_now_iso(),
                )
                records["spending_plan"] = project_spending_plan(reconciled_plan)
            answer = _fallback_answer(records)
            agent_steps.append({"step": step + 1, "action": "DETERMINISTIC_FALLBACK", "tools": []})

        bill_cmp: dict[str, object] | None = None
        raw_cmp = raw_summary.get("billComparison") if raw_summary is not None else None
        if isinstance(raw_cmp, dict):
            bill_cmp = dict(raw_cmp)

        provenance = list(state.get("provenance_tags", []))
        if tools_called and "L2_TRUSTED_DB" not in provenance:
            provenance.append("L2_TRUSTED_DB")
        return {
            "planning_rounds_used": rounds_used,
            "result": AgentTurnResult(
                outcome="ANSWERED",
                answer=answer,
                updated_pending_state=state.get("pending_state"),
                spending_plan=reconciled_plan if reconciled_plan is not None else existing_plan,
                bill_comparison=bill_cmp,
                tools_called=tools_called,
                provenance_tags=provenance,
                autonomy_tier="READ_LOOP",
                agent_steps=agent_steps,
            ),
        }

    return analysis_loop_node
