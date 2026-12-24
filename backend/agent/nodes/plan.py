"""Plan: choose 3 peers (same-SIC shortlist -> cheap LLM pick) and news search queries."""

from __future__ import annotations

from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, Field

from agent.llm import BudgetExceeded, call_llm_structured
from agent.nodes.common import log, node
from agent.state import AgentState
from tools import edgar
from tools.http import ToolError

N_PEERS = 3


class PlanOut(BaseModel):
    peer_tickers: list[str] = Field(description="Exactly 3 tickers chosen from the candidate list")
    news_queries: list[str] = Field(description="2-3 web news search queries")


def default_queries(company: dict[str, Any]) -> list[str]:
    name, ticker = company["name"], company["ticker"]
    return [f"{name} {ticker} stock news", f"{name} earnings guidance"]


def finalize_plan(
    out: PlanOut | None, candidates: list[edgar.CompanyRef], company: dict[str, Any]
) -> tuple[list[edgar.CompanyRef], list[str]]:
    """Validate the LLM's choices against real data; pad from deterministic defaults."""
    by_ticker = {c.ticker: c for c in candidates}
    peers: list[edgar.CompanyRef] = []
    for t in out.peer_tickers if out else []:
        c = by_ticker.get(t.strip().upper())
        if c and c not in peers:
            peers.append(c)
    for c in candidates:  # pad with largest same-SIC companies
        if len(peers) >= N_PEERS:
            break
        if c not in peers:
            peers.append(c)

    queries = [q.strip() for q in (out.news_queries if out else []) if q.strip()][:2]
    queries = [*default_queries(company)[:1], *queries]
    return peers[:N_PEERS], list(dict.fromkeys(queries))[:3]


@node("plan")
async def plan(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    company = state["company"]
    assert company is not None
    errors: list[str] = []

    candidates: list[edgar.CompanyRef] = []
    if company.get("sic"):
        try:
            ciks = await edgar.get_sic_ciks(company["sic"])
            rows = await edgar.load_ticker_map()
            candidates = edgar.rank_peer_candidates(ciks, rows, exclude_cik=company["cik"])
        except ToolError as e:
            errors.append(f"peers: {e}")

    out: PlanOut | None = None
    try:
        cand_txt = "\n".join(f"- {c.ticker}: {c.name}" for c in candidates) or "(none)"
        out, _ = await call_llm_structured(
            "fast",
            [
                SystemMessage(
                    "You plan research for an equity analyst. Choose the companies from the "
                    "candidate list that are the closest direct competitors (similar products "
                    "and customers), and write concise web news search queries about the target "
                    "company's recent developments. Only use tickers from the list."
                ),
                HumanMessage(
                    f"Target: {company['name']} ({company['ticker']}), industry: "
                    f"{company.get('sic_description')}\nCandidates (same SIC code, largest first):\n"
                    f"{cand_txt}\n\nReturn {N_PEERS} peer_tickers and 2 news_queries."
                ),
            ],
            PlanOut,
            node="plan",
            config=config,
        )
    except (BudgetExceeded, TimeoutError, Exception) as e:  # planning has a full fallback
        log.warning("plan LLM failed, using defaults: %s", e)
        errors.append(f"plan: LLM unavailable ({type(e).__name__}); used defaults")

    peers, queries = finalize_plan(out, candidates, company)
    log.info("plan peers=%s queries=%s", [p.ticker for p in peers], queries)
    return {
        "peer_refs": [p.model_dump() for p in peers],
        "news_queries": queries,
        "errors": errors,
    }
