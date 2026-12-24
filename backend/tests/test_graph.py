"""End-to-end graph run with all tools and the LLM faked: checks wiring + graceful degradation."""

from __future__ import annotations

from itertools import cycle
from pathlib import Path
from typing import Any

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

import agent.llm as llm
from agent.graph import build_graph
from agent.llm import new_tracker
from tests.test_analyze import SERIES
from tools import edgar, news, prices
from tools.http import ToolError

TICKERS = [
    {"cik": 1, "ticker": "TST", "name": "Test Co"},
    {"cik": 2, "ticker": "PEER", "name": "Peer Co"},
]


@pytest.fixture
def fake_world(monkeypatch: pytest.MonkeyPatch) -> None:
    async def tickers() -> list[dict[str, Any]]:
        return TICKERS

    async def submissions(cik: int) -> dict[str, Any]:
        return {
            "name": "Test Co",
            "sic": "1234",
            "sic_description": "Widgets",
            "filings": [
                {
                    "form": "10-K",
                    "accession": "0001-26-1",
                    "filing_date": "2026-02-01",
                    "report_date": "2025-12-31",
                    "primary_document": "t.htm",
                }
            ],
        }

    async def facts(cik: int) -> dict[str, Any]:
        return {
            "cik": cik,
            "url": f"https://facts/{cik}",
            "entity_name": f"E{cik}",
            "series": SERIES,
        }

    async def tenk(cik: int, filing: dict[str, Any]) -> dict[str, Any]:
        return {
            "url": "https://sec/10k",
            "accession": "a",
            "filing_date": "2026-02-01",
            "report_date": "2025-12-31",
            "sections": {"business": "We make widgets.", "risk_factors": "Risk.", "mdna": "x"},
            "risk_headings": [f"Risk heading number {i} about widget demand." for i in range(6)],
        }

    async def sic(s: str) -> list[int]:
        return [2]

    async def quote(t: str) -> dict[str, Any]:
        return {
            "ticker": t.upper(),
            "price": 50.0,
            "market_cap": None,
            "as_of": "2026-12-14",
            "provider": "yfinance",
            "url": f"https://q/{t}",
        }

    async def news_down(q: str, days: int = 90, max_results: int = 10) -> list[dict[str, Any]]:
        raise ToolError("all news providers down")

    monkeypatch.setattr(edgar, "load_ticker_map", tickers)
    monkeypatch.setattr(edgar, "get_submissions", submissions)
    monkeypatch.setattr(edgar, "get_company_facts", facts)
    monkeypatch.setattr(edgar, "get_10k_sections", tenk)
    monkeypatch.setattr(edgar, "get_sic_ciks", sic)
    monkeypatch.setattr(prices, "get_quote", quote)
    monkeypatch.setattr(news, "search_news", news_down)

    fake = GenericFakeChatModel(messages=cycle([AIMessage("Widgets are made here. [S1]")]))
    monkeypatch.setattr(llm, "get_chat_model", lambda role, max_output_tokens: fake)


async def test_graph_produces_brief_when_news_fails(fake_world: None) -> None:
    st = await build_graph().ainvoke(
        {
            "query": "TST",
            "sources": [],
            "errors": [],
            "cost_usd": 0.0,
            "tokens": 0,
            "fix_attempts": 0,
        },
        config={"configurable": {"tracker": new_tracker()}},
    )
    md = st["brief_md"]
    assert md.startswith("# Test Co (TST)")
    for h in (
        "Company snapshot",
        "Financials",
        "Valuation vs peers",
        "Top developments",
        "Bull case",
        "Key risks",
        "Sources",
    ):
        assert h in md
    # news failed -> that section degrades, everything else still renders
    assert "_Section unavailable: no news found" in md
    assert any("news" in e for e in st["errors"])
    assert "| FY2024 (ended 2024-12-31) | $150 |" in md
    assert "Peer Co (PEER)" in md
    assert "Widgets are made here. [S1]" in md


async def test_graph_stops_on_unresolvable_company(fake_world: None) -> None:
    st = await build_graph().ainvoke({"query": "nothing like this", "sources": [], "errors": []})
    assert st["company"] is None and "brief_md" not in st


async def test_graph_budget_exhausted_degrades_sections(
    fake_world: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(llm, "price_for", lambda p, m: (1000.0, 1000.0))  # absurdly expensive
    st = await build_graph().ainvoke(
        {"query": "TST", "sources": [], "errors": []},
        config={"configurable": {"tracker": new_tracker()}},
    )
    assert "run budget exhausted" in st["brief_md"]
    assert "| FY2024 (ended 2024-12-31) | $150 |" in st["brief_md"]  # code sections intact


async def test_live_mode_streams_and_returns_final_state(
    fake_world: None, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from agent.run import run

    r = await run("TST", out_dir=tmp_path, live=True)
    out = capsys.readouterr().out
    assert ">> fetch_news started" in out and "OK write_brief done" in out
    assert "writing snapshot" in out and "Widgets are made here." in out
    assert r["state"]["brief_md"].startswith("# Test Co (TST)")
