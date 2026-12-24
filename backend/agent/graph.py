"""LangGraph wiring.

resolve_company -> plan -> [fetch_financials | fetch_filings_text | fetch_news | fetch_peers]
                -> analyze -> write_brief -> END
(verify / fix loop is added in Phase 2.)
"""

from __future__ import annotations

from typing import Literal

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from agent.nodes.analyze import analyze
from agent.nodes.fetch import fetch_filings_text, fetch_financials, fetch_news, fetch_peers
from agent.nodes.plan import plan
from agent.nodes.resolve import resolve_company
from agent.nodes.write import write_brief
from agent.state import AgentState

FETCH_NODES = ["fetch_financials", "fetch_filings_text", "fetch_news", "fetch_peers"]


def _after_resolve(state: AgentState) -> Literal["plan", "__end__"]:
    return "plan" if state.get("company") else END


def build_graph() -> CompiledStateGraph:
    g = StateGraph(AgentState)
    g.add_node("resolve_company", resolve_company)
    g.add_node("plan", plan)
    g.add_node("fetch_financials", fetch_financials)
    g.add_node("fetch_filings_text", fetch_filings_text)
    g.add_node("fetch_news", fetch_news)
    g.add_node("fetch_peers", fetch_peers)
    g.add_node("analyze", analyze)
    g.add_node("write_brief", write_brief)

    g.add_edge(START, "resolve_company")
    g.add_conditional_edges("resolve_company", _after_resolve, ["plan", END])
    for n in FETCH_NODES:  # fan-out: these run concurrently in one superstep
        g.add_edge("plan", n)
    g.add_edge(FETCH_NODES, "analyze")  # fan-in: waits for all four
    g.add_edge("analyze", "write_brief")
    g.add_edge("write_brief", END)
    return g.compile()
