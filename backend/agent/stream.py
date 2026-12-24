"""Run the graph and yield simple progress events (used by both the CLI and the API).

Event shapes:
  {"type": "node_start", "node": str, "t": float}
  {"type": "node_end",   "node": str, "t": float}
  {"type": "section_start", "section": str, "t": float}
  {"type": "token", "section": str, "text": str}
  {"type": "final", "state": dict}           # last event; full graph state
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from typing import Any

from agent.graph import build_graph
from agent.llm import CostTracker

NODES = {
    "resolve_company",
    "plan",
    "fetch_financials",
    "fetch_filings_text",
    "fetch_news",
    "fetch_peers",
    "analyze",
    "write_brief",
}


def initial_state(query: str) -> dict[str, Any]:
    return {
        "query": query,
        "sources": [],
        "errors": [],
        "cost_usd": 0.0,
        "tokens": 0,
        "fix_attempts": 0,
    }


async def stream_run(
    query: str, tracker: CostTracker, callbacks: list[Any] | None = None
) -> AsyncIterator[dict[str, Any]]:
    t0 = time.perf_counter()
    config: dict[str, Any] = {
        "callbacks": callbacks or [],
        "configurable": {"tracker": tracker},
        "run_name": f"brief:{query}",
        "metadata": {"query": query},
    }
    final: Any = None
    sections: dict[str, str] = {}  # langchain run_id -> section name

    def t() -> float:
        return round(time.perf_counter() - t0, 2)

    async for ev in build_graph().astream_events(initial_state(query), config=config, version="v2"):
        kind, name = ev["event"], ev.get("name", "")
        meta = ev.get("metadata") or {}
        node = meta.get("langgraph_node")
        if kind == "on_chain_start" and name in NODES and node == name:
            yield {"type": "node_start", "node": name, "t": t()}
        elif kind == "on_chain_end" and name in NODES and node == name:
            yield {"type": "node_end", "node": name, "t": t()}
        elif kind == "on_chat_model_start" and node == "write_brief":
            sections[ev["run_id"]] = meta.get("section", "section")
            yield {"type": "section_start", "section": sections[ev["run_id"]], "t": t()}
        elif kind == "on_chat_model_stream" and node == "write_brief":
            text = ev["data"]["chunk"].content
            if text:
                yield {
                    "type": "token",
                    "section": sections.get(ev["run_id"], "section"),
                    "text": str(text),
                }
        elif kind == "on_chain_end" and not ev.get("parent_ids"):
            final = ev["data"]["output"]
    yield {"type": "final", "state": final or {}}
