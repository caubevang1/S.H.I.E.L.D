"""Tiered Autonomy · autopay setup proposal node (Doc 12 §12.2 Nhánh D).

The agent only *proposes* standing-mandate terms. It never creates, signs or widens a mandate:
the user must confirm the proposal on the Trusted Autopay Card with the demo PIN
(`POST /api/v1/autopay-mandates`).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from app.modules.agent.nodes import TurnState, _append_unique, _format_vnd
from app.modules.agent.ports import AgentTurnResult
from app.modules.agent.schemas import SetAutopayProposal
from app.modules.agentshield.ports import AuthenticatedContext, ToolGatewayPort
from app.modules.shared.constants import AUTOPAY_MAX_AMOUNT_VND
from langgraph.runtime import Runtime


def make_autopay_setup_node(
    gateway: ToolGatewayPort,
) -> Callable[[TurnState, Runtime[AuthenticatedContext]], Awaitable[dict[str, object]]]:
    async def autopay_setup_node(
        state: TurnState, runtime: Runtime[AuthenticatedContext]
    ) -> dict[str, object]:
        proposal = state["proposal"]
        assert isinstance(proposal, SetAutopayProposal)
        max_amount = proposal.slots.maxAmountVnd
        assert max_amount is not None
        if max_amount > AUTOPAY_MAX_AMOUNT_VND:
            return {
                "result": AgentTurnResult(
                    outcome="DECLINED",
                    answer=(
                        f"Hạn mức ủy quyền {_format_vnd(max_amount)} vượt mức tối đa "
                        f"{_format_vnd(AUTOPAY_MAX_AMOUNT_VND)} cho mỗi hóa đơn trong sandbox. "
                        "Bạn có thể đặt hạn mức thấp hơn."
                    ),
                    reason_code="OVER_LIMIT",
                    updated_pending_state=None,
                )
            }

        merchants = await gateway.list_merchants(runtime.context, category="UTILITY")
        tools = _append_unique(state.get("tools_called"), "list_merchants")
        prov = _append_unique(state.get("provenance_tags"), "L2_TRUSTED_DB")
        verified = [m for m in merchants if m.get("verified") is True]
        if not verified:
            return {
                "result": AgentTurnResult(
                    outcome="DECLINED",
                    answer=(
                        "Chưa có nhà cung cấp điện đã xác minh trong registry để ủy quyền "
                        "tự trả hóa đơn."
                    ),
                    reason_code="MERCHANT_UNVERIFIED",
                    updated_pending_state=None,
                    tools_called=tools,
                    provenance_tags=prov,
                )
            }
        merchant = verified[0]
        merchant_name = str(merchant["displayName"])
        return {
            "result": AgentTurnResult(
                outcome="AUTOPAY_SETUP_READY",
                answer=(
                    f"Mình đã chuẩn bị đề xuất ủy quyền tự trả hóa đơn điện của {merchant_name} "
                    f"khi mỗi hóa đơn không quá {_format_vnd(max_amount)}. Ủy quyền chỉ áp dụng "
                    "cho hóa đơn điện, mỗi hóa đơn tối đa một lần, có thời hạn và thu hồi được. "
                    "Chưa có quyền nào được cấp: bạn hãy kiểm tra thẻ ủy quyền và xác nhận "
                    "bằng mã PIN."
                ),
                updated_pending_state=None,
                tools_called=tools,
                provenance_tags=prov,
                autopay_proposal={
                    "merchantId": str(merchant["merchantId"]),
                    "merchantName": merchant_name,
                    "billType": "ELECTRICITY",
                    "maxAmountVnd": max_amount,
                },
            )
        }

    return autopay_setup_node
