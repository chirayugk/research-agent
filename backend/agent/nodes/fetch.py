"""Parallel fetch nodes. Pure code, no LLM. Each degrades to an `errors` entry on failure."""

from __future__ import annotations

import asyncio
from typing import Any

from langchain_core.runnables import RunnableConfig

from agent.nodes.common import node
from agent.state import AgentState, Source
from tools import edgar, news, prices
from tools.http import ToolError


def _facts_source(facts: dict[str, Any], ticker: str) -> Source:
    return Source.make(
        "sec_facts",
        f"SEC XBRL company facts (10-K data) — {facts.get('entity_name') or ticker}",
        facts["url"],
        publisher="SEC EDGAR",
        about=ticker,
    )


def _quote_source(q: dict[str, Any]) -> Source:
    # Key includes the date: today's price is a different source from yesterday's.
    return Source.make(
        "market",
        f"{q['ticker']} share price",
        f"{q['url']}#{q['as_of']}",
        publisher=q["provider"],
        published=q["as_of"],
        about=q["ticker"],
    )


@node("fetch_financials", swallow_errors=True)
async def fetch_financials(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    c = state["company"]
    assert c is not None
    facts_res, quote_res = await asyncio.gather(
        edgar.get_company_facts(c["cik"]), prices.get_quote(c["ticker"]), return_exceptions=True
    )
    out: dict[str, Any] = {"sources": [], "errors": []}
    if isinstance(facts_res, BaseException):
        out["financials"] = None
        out["errors"].append(f"financials: {facts_res}")
    else:
        out["financials"] = facts_res
        out["sources"].append(_facts_source(facts_res, c["ticker"]))
    if isinstance(quote_res, BaseException):
        out["quote"] = None
        out["errors"].append(f"price: {quote_res}")
    else:
        out["quote"] = quote_res
        out["sources"].append(_quote_source(quote_res))
    return out


@node("fetch_filings_text", swallow_errors=True)
async def fetch_filings_text(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    c = state["company"]
    assert c is not None
    sub = await edgar.get_submissions(c["cik"])
    filing = edgar.latest_10k(sub)
    if filing is None:
        return {"filing": None, "errors": ["filing: no 10-K found in recent filings"]}
    data = await edgar.get_10k_sections(c["cik"], filing)
    src = Source.make(
        "sec_filing",
        f"{c['name']} Form 10-K for period ending {data['report_date']} (filed {data['filing_date']})",
        data["url"],
        publisher="SEC EDGAR",
        published=data["filing_date"],
        about=c["ticker"],
    )
    missing = [k for k, v in data["sections"].items() if not v]
    errs = [f"filing: could not extract sections {missing}"] if missing else []
    return {"filing": data, "sources": [src], "errors": errs}


@node("fetch_news", swallow_errors=True)
async def fetch_news(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    queries = state.get("news_queries") or []
    results = await asyncio.gather(*(news.search_news(q) for q in queries), return_exceptions=True)
    items: list[news.NewsItem] = []
    errors = []
    for q, r in zip(queries, results, strict=True):
        if isinstance(r, BaseException):
            errors.append(f"news[{q}]: {r}")
        else:
            items.extend(news.NewsItem(**x) for x in r)
    c = state["company"]
    assert c is not None
    items = news.filter_recent(items, days=90)
    items = [i for i in items if news.is_relevant(i, c["name"], c["ticker"])]
    items.sort(key=lambda i: i.published or "", reverse=True)
    items = items[:12]
    if not items:
        return {"news": [], "errors": errors or ["news: no results in the last 90 days"]}
    sources = [
        Source.make(
            "news",
            i.title,
            i.url,
            publisher=i.publisher,
            published=i.published,
            about=c["ticker"],
        )
        for i in items
    ]
    return {"news": [i.model_dump() for i in items], "sources": sources, "errors": errors}


@node("fetch_peers", swallow_errors=True)
async def fetch_peers(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    refs = state.get("peer_refs") or []
    if not refs:
        return {"peers": [], "errors": ["peers: no same-industry peers found"]}

    async def one(ref: dict[str, Any]) -> dict[str, Any]:
        f, q = await asyncio.gather(
            edgar.get_company_facts(ref["cik"]),
            prices.get_quote(ref["ticker"]),
            return_exceptions=True,
        )
        return {
            "ref": ref,
            "financials": None if isinstance(f, BaseException) else f,
            "quote": None if isinstance(q, BaseException) else q,
            "errors": [str(x) for x in (f, q) if isinstance(x, BaseException)],
        }

    peers = await asyncio.gather(*(one(r) for r in refs))
    sources: list[Source] = []
    errors: list[str] = []
    for p in peers:
        t = p["ref"]["ticker"]
        if p["financials"]:
            sources.append(_facts_source(p["financials"], t))
        if p["quote"]:
            sources.append(_quote_source(p["quote"]))
        errors += [f"peer {t}: {e}" for e in p.pop("errors")]
    return {"peers": peers, "sources": sources, "errors": errors}


__all__ = ["ToolError", "fetch_filings_text", "fetch_financials", "fetch_news", "fetch_peers"]
