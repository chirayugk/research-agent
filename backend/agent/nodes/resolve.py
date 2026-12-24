from __future__ import annotations

from typing import Any

from langchain_core.runnables import RunnableConfig

from agent.nodes.common import log, node
from agent.state import AgentState
from tools import edgar
from tools.http import ToolError


@node("resolve_company")
async def resolve_company(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    res = await edgar.resolve_company(state["query"])
    if res.match is None:
        return {
            "company": None,
            "candidates": [c.model_dump() for c in res.candidates],
            "errors": [f"resolve_company: {res.reason} for {state['query']!r}"],
        }

    company: dict[str, Any] = res.match.model_dump()
    try:
        sub = await edgar.get_submissions(res.match.cik)
        company |= {
            "name": sub.get("name") or company["name"],
            "sic": sub.get("sic"),
            "sic_description": sub.get("sic_description"),
            "exchanges": sub.get("exchanges"),
            "fiscal_year_end": sub.get("fiscal_year_end"),
        }
    except ToolError as e:
        log.warning("submissions unavailable: %s", e)
        return {"company": company, "candidates": [], "errors": [f"submissions: {e}"]}
    return {"company": company, "candidates": []}
