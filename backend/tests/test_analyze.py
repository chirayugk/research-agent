from __future__ import annotations

import math
from typing import Any

import pytest

from agent.llm import BudgetExceeded, CostTracker
from agent.nodes.analyze import (
    assign_source_ids,
    compute_financials,
    fiscal_year_label,
    revenue_cagr,
    run_analysis,
    valuation_row,
)
from agent.state import Source


def rows(pairs: list[tuple[str, float]]) -> list[dict[str, Any]]:
    return [
        {"end": e, "val": v, "filed": "x", "accn": "a", "form": "10-K", "tag": "t"}
        for e, v in pairs
    ]


SERIES: dict[str, list[dict[str, Any]]] = {
    "revenue": rows([("2022-12-31", 100.0), ("2023-12-31", 120.0), ("2024-12-31", 150.0)]),
    "gross_profit": rows([("2022-12-31", 40.0), ("2023-12-31", 50.0)]),  # 2024 missing -> derived
    "cost_of_revenue": rows([("2024-12-31", 90.0)]),
    "operating_income": rows([("2022-12-31", 20.0), ("2023-12-31", 24.0), ("2024-12-31", 30.0)]),
    "net_income": rows([("2022-12-31", 15.0), ("2023-12-31", 18.0), ("2024-12-31", 22.5)]),
    "cfo": rows([("2022-12-31", 25.0), ("2023-12-31", 30.0), ("2024-12-31", 40.0)]),
    "capex": rows([("2022-12-31", 5.0), ("2023-12-31", 6.0), ("2024-12-31", 10.0)]),
    "eps_diluted": rows([("2024-12-31", 2.0)]),
    "diluted_shares": rows([("2024-12-31", 11.0)]),
    "cash": rows([("2024-12-31", 30.0)]),
    "long_term_debt_noncurrent": rows([("2024-12-31", 40.0)]),
    "long_term_debt_current": rows([("2024-12-31", 10.0)]),
    "commercial_paper": rows([("2024-12-31", 5.0)]),
    "shares_outstanding": rows([("2025-02-01", 10.0)]),
}


def test_compute_financials_ratios_and_growth() -> None:
    df = compute_financials(SERIES)
    assert list(df["fy"]) == ["FY2022", "FY2023", "FY2024"]
    last = df.iloc[-1]
    assert last["gross_profit"] == 60.0  # revenue - cost_of_revenue fallback
    assert last["gross_margin"] == pytest.approx(0.40)
    assert last["operating_margin"] == pytest.approx(0.20)
    assert last["fcf"] == 30.0
    assert last["fcf_margin"] == pytest.approx(0.20)
    assert last["revenue_growth"] == pytest.approx(0.25)
    assert math.isnan(df.iloc[0]["revenue_growth"])


def test_growth_not_computed_across_gap_years() -> None:
    s = {"revenue": rows([("2020-12-31", 100.0), ("2022-12-31", 150.0)])}
    df = compute_financials(s)
    assert math.isnan(df.iloc[-1]["revenue_growth"])


def test_cagr() -> None:
    df = compute_financials(SERIES)
    cagr, yrs = revenue_cagr(df)
    assert yrs == 2 and cagr == pytest.approx((150 / 100) ** 0.5 - 1)


def test_fiscal_year_label_52_53_week() -> None:
    assert fiscal_year_label("2025-09-27") == "FY2025"
    assert fiscal_year_label("2023-01-01") == "FY2022"
    assert fiscal_year_label("2025-01-31") == "FY2025"


def test_valuation_row_uses_sec_shares_when_no_market_cap() -> None:
    v = valuation_row("TST", "Test", {"series": SERIES}, {"price": 50.0, "market_cap": None})
    assert v is not None
    assert v["market_cap"] == 500.0  # 50 * 10 shares (cover page)
    assert v["pe"] == pytest.approx(25.0)  # 50 / 2.0
    # EV = 500 + (40 + 10 + 5) - 30 = 525 ; / revenue 150
    assert v["ev"] == pytest.approx(525.0)
    assert v["ev_revenue"] == pytest.approx(3.5)


def test_valuation_negative_eps_gives_no_pe() -> None:
    s = {**SERIES, "eps_diluted": rows([("2024-12-31", -1.0)])}
    v = valuation_row("TST", "Test", {"series": s}, {"price": 50.0, "market_cap": 1000.0})
    assert v is not None and v["pe"] is None and v["market_cap"] == 1000.0


def test_valuation_without_quote() -> None:
    v = valuation_row("TST", "Test", {"series": SERIES}, None)
    assert v is not None and v["price"] is None and v["pe"] is None and v["ev_revenue"] is None


def test_assign_source_ids_dedupes_and_orders() -> None:
    srcs = [
        Source.make("news", "old", "https://n/old", published="2026-10-01", about="T"),
        Source.make("sec_facts", "peer facts", "https://p/facts", about="P"),
        Source.make("market", "T price", "https://t/px", about="T"),
        Source.make("news", "new", "https://n/new", published="2026-12-01", about="T"),
        Source.make("sec_filing", "T 10-K", "https://t/10k", about="T"),
        Source.make("sec_filing", "T 10-K dup", "https://t/10k", about="T"),
    ]
    out = assign_source_ids(srcs, "T")
    assert [(s.id, s.title) for s in out] == [
        ("S1", "T 10-K"),
        ("S2", "T price"),
        ("S3", "new"),
        ("S4", "old"),
        ("S5", "peer facts"),
    ]


def _state() -> dict[str, Any]:
    t_facts = {"url": "https://facts/T", "series": SERIES, "entity_name": "Test"}
    p_facts = {"url": "https://facts/P", "series": SERIES, "entity_name": "Peer"}
    return {
        "company": {"cik": 1, "ticker": "TST", "name": "Test Co"},
        "financials": t_facts,
        "quote": {"price": 50.0, "market_cap": None},
        "peers": [
            {
                "ref": {"ticker": "PEER", "name": "Peer Co"},
                "financials": p_facts,
                "quote": {"price": 30.0, "market_cap": None},
            }
        ],
        "sources": [
            Source.make("sec_facts", "T facts", "https://facts/T", about="TST"),
            Source.make("market", "TST price", "https://px/TST", about="TST"),
            Source.make("sec_facts", "P facts", "https://facts/P", about="PEER"),
            Source.make("market", "PEER price", "https://px/PEER", about="PEER"),
        ],
    }


def test_run_analysis_facts_are_formatted_and_cited() -> None:
    a = run_analysis(_state())  # type: ignore[arg-type]
    valid = {s["id"] for s in a["sources"]}
    facts = {f["label"]: f for f in a["facts"]}
    assert facts["FY2024 revenue"]["value"] == "$150"
    assert facts["FY2024 revenue growth (YoY)"]["value"] == "25.0%"
    assert facts["TST P/E (FY2024 diluted EPS)"]["value"] == "25.0x"
    assert facts["Peer median P/E"]["value"] == "15.0x"  # 30 / 2.0
    for f in a["facts"]:
        assert f["source_ids"], f"fact without source: {f}"
        assert set(f["source_ids"]) <= valid
    assert [r["ticker"] for r in a["valuation_table"]] == ["TST", "PEER"]
    assert a["financials_source"] == "S1"


def test_run_analysis_with_missing_data_degrades() -> None:
    st = _state()
    st["financials"] = None
    st["peers"] = []
    a = run_analysis(st)  # type: ignore[arg-type]
    assert a["financials_table"] == [] and a["valuation_table"] == [] and a["facts"] == []


# ---------------------------------------------------------------- budget


def test_budget_reservation_blocks_overspend() -> None:
    t = CostTracker(budget_usd=0.01, budget_tokens=10**9)
    price = (1.0, 2.0)  # $ per 1M tokens
    r1 = t.reserve(2000, 1000, price)  # $0.004 reserved
    t.reserve(2000, 1000, price)  # $0.008 reserved
    with pytest.raises(BudgetExceeded):
        t.reserve(2000, 1000, price)  # would reach $0.012
    t.release(r1)
    t.record("n", 2000, 1000, price)
    assert t.usd == pytest.approx(0.004) and t.by_node["n"]["calls"] == 1


def test_token_budget() -> None:
    t = CostTracker(budget_usd=100, budget_tokens=1000)
    with pytest.raises(BudgetExceeded):
        t.reserve(900, 200, (0.0, 0.0))
