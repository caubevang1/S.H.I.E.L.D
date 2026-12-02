from __future__ import annotations

from typing import Any, cast

from app.modules.agent.analysis import make_analysis_loop_node
from app.modules.agent.autopay_setup import make_autopay_setup_node
from app.modules.agent.nodes import (
    TurnInput,
    TurnState,
    make_bill_lookup_node,
    make_blocked_untrusted_node,
    make_cinema_fetch_node,
    make_cinema_plan_node,
    make_cinema_quote_node,
    make_extract_intent_node,
    make_fast_contact_node,
    make_merge_and_route_node,
    make_propose_draft_node,
    make_query_lookup_node,
    make_sanitize_node,
    make_steward_plan_node,
    make_transfer_lookup_node,
    route_after_cinema_fetch,
    route_after_cinema_plan,
    route_after_fast_contact,
    route_after_lookup,
    route_after_merge,
    route_after_sanitize,
    route_after_steward,
)
from app.modules.agent.ports import LLMProviderPort
from app.modules.agentshield.ports import AuthenticatedContext, ToolGatewayPort
from langgraph.graph import END, START, StateGraph


def build_agent_graph(llm: LLMProviderPort, gateway: ToolGatewayPort) -> Any:
    """Compile Hybrid Guarded LangGraph (Doc 12 §12.2)."""
    graph = StateGraph(
        TurnState,
        input_schema=TurnInput,
        context_schema=AuthenticatedContext,
    )
    graph.add_node("sanitize", cast(Any, make_sanitize_node()))
    graph.add_node("blocked_untrusted", cast(Any, make_blocked_untrusted_node()))
    graph.add_node("fast_contact", cast(Any, make_fast_contact_node(gateway)))
    graph.add_node("extract_intent", cast(Any, make_extract_intent_node(llm)))
    graph.add_node("merge_and_route", cast(Any, make_merge_and_route_node()))
    graph.add_node("transfer_lookup", cast(Any, make_transfer_lookup_node(gateway)))
    graph.add_node("bill_lookup", cast(Any, make_bill_lookup_node(gateway)))
    graph.add_node("cinema_fetch", cast(Any, make_cinema_fetch_node(gateway)))
    graph.add_node("cinema_plan", cast(Any, make_cinema_plan_node(llm)))
    graph.add_node("cinema_quote", cast(Any, make_cinema_quote_node(gateway)))
    graph.add_node("query_lookup", cast(Any, make_query_lookup_node(gateway)))
    graph.add_node("steward_plan", cast(Any, make_steward_plan_node(gateway)))
    graph.add_node("propose_draft", cast(Any, make_propose_draft_node(gateway)))
    graph.add_node("analysis_loop", cast(Any, make_analysis_loop_node(llm, gateway)))
    graph.add_node("autopay_setup", cast(Any, make_autopay_setup_node(gateway)))

    graph.add_edge(START, "sanitize")
    graph.add_conditional_edges(
        "sanitize",
        route_after_sanitize,
        {
            "blocked_untrusted": "blocked_untrusted",
            "fast_contact": "fast_contact",
            "extract_intent": "extract_intent",
        },
    )
    graph.add_edge("blocked_untrusted", END)
    graph.add_conditional_edges(
        "fast_contact",
        route_after_fast_contact,
        {"propose_draft": "propose_draft", "finish": END},
    )
    graph.add_edge("extract_intent", "merge_and_route")
    graph.add_conditional_edges(
        "merge_and_route",
        route_after_merge,
        {
            "transfer_lookup": "transfer_lookup",
            "bill_lookup": "bill_lookup",
            "cinema_fetch": "cinema_fetch",
            "query_lookup": "query_lookup",
            "steward_plan": "steward_plan",
            "analysis_loop": "analysis_loop",
            "autopay_setup": "autopay_setup",
            "finish": END,
        },
    )
    graph.add_conditional_edges(
        "steward_plan",
        route_after_steward,
        {
            "propose_draft": "propose_draft",
            "transfer_lookup": "transfer_lookup",
            "finish": END,
        },
    )
    graph.add_conditional_edges(
        "transfer_lookup",
        route_after_lookup,
        {"propose_draft": "propose_draft", "finish": END},
    )
    graph.add_conditional_edges(
        "bill_lookup",
        route_after_lookup,
        {"propose_draft": "propose_draft", "finish": END},
    )
    graph.add_conditional_edges(
        "cinema_fetch",
        route_after_cinema_fetch,
        {"cinema_plan": "cinema_plan", "finish": END},
    )
    graph.add_conditional_edges(
        "cinema_plan",
        route_after_cinema_plan,
        {"cinema_quote": "cinema_quote", "finish": END},
    )
    graph.add_conditional_edges(
        "cinema_quote",
        route_after_lookup,
        {"propose_draft": "propose_draft", "finish": END},
    )
    graph.add_edge("propose_draft", END)
    graph.add_edge("query_lookup", END)
    graph.add_edge("analysis_loop", END)
    graph.add_edge("autopay_setup", END)
    return graph.compile()
