from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, NotRequired, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from m0_contacts import AuthenticatedSession, ContactMatch, ContactToolPort, LookupErrorCode
from m0_intent import IntentProposal, propose_intent


@dataclass(frozen=True, slots=True)
class RecipientResolution:
    outcome: Literal["CONTACT_RESOLVED", "CONTACT_NOT_FOUND", "CONTACT_AMBIGUOUS"] | LookupErrorCode
    recipient: ContactMatch | None = None
    options: tuple[ContactMatch, ...] = ()
    question: str | None = None


class TurnInput(TypedDict):
    text: str


class TurnOutput(TypedDict):
    proposal: IntentProposal
    resolution: NotRequired[RecipientResolution]


class TurnState(TurnInput, TurnOutput):
    pass


def build_contact_graph(adapter: Callable[[str], str], gateway: ContactToolPort):
    def classify(state: TurnInput) -> TurnOutput:
        return {"proposal": propose_intent(state["text"], adapter)}

    def route(state: TurnState) -> Literal["lookup", "finish"]:
        proposal = state["proposal"]
        if proposal.intent == "TRANSFER" and proposal.status == "READY_FOR_DRAFT":
            return "lookup"
        return "finish"

    def lookup(state: TurnState, runtime: Runtime[AuthenticatedSession]) -> dict[str, RecipientResolution]:
        name = state["proposal"].slots["recipientName"]
        result = gateway.call_tool(runtime.context, "find_contacts", {"query": name})
        if result.error is not None:
            resolution = RecipientResolution(result.error)
        elif not result.contacts:
            resolution = RecipientResolution("CONTACT_NOT_FOUND", question="Bạn nhập lại tên người nhận được không?")
        elif len(result.contacts) > 1:
            resolution = RecipientResolution(
                "CONTACT_AMBIGUOUS", options=result.contacts, question="Bạn muốn chọn người nhận nào?"
            )
        else:
            resolution = RecipientResolution("CONTACT_RESOLVED", recipient=result.contacts[0])
        return {"resolution": resolution}

    graph = StateGraph(TurnState, input_schema=TurnInput, output_schema=TurnOutput, context_schema=AuthenticatedSession)
    graph.add_node("classify", classify)
    graph.add_node("lookup", lookup)
    graph.add_edge(START, "classify")
    graph.add_conditional_edges("classify", route, {"lookup": "lookup", "finish": END})
    graph.add_edge("lookup", END)
    return graph.compile()
