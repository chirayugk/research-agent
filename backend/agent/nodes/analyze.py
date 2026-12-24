"""Analyze: pure pandas. Computes every ratio, growth rate, and multiple in the brief.

No LLM here. Output is (a) tables rendered directly by code and (b) a numbered list of
pre-formatted Facts that the writer may quote verbatim. Also assigns source IDs (S1..Sn).
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd
from langchain_core.runnables import RunnableConfig

from agent import fmt
from agent.nodes.common import node
from agent.state import AgentState, Fact, Source

N_YEARS = 5
KIND_ORDER = {"sec_filing": 0, "sec_facts": 1, "market": 2, "news": 3}


# --------------------------------------------------------------------------- sources


def assign_source_ids(sources: list[Source], target_ticker: str | None) -> list[Source]:
    """Dedupe by key and number deterministically: target filings/data first, news, then peers."""
    uniq: dict[str, Source] = {}
    for s in sources:
        uniq.setdefault(s.key, s)

    allsrc = list(uniq.values())
    news = sorted(
        (s for s in allsrc if s.kind == "news"), key=lambda s: s.published or "", reverse=True
    )
    data = [s for s in allsrc if s.kind != "news"]
    target = sorted((s for s in data if s.about == target_ticker), key=lambda s: KIND_ORDER[s.kind])
    peers = sorted(
        (s for s in data if s.about != target_ticker),
        key=lambda s: (s.about or "", KIND_ORDER[s.kind]),
    )
    ordered = [*target, *news, *peers]
    return [s.model_copy(update={"id": f"S{i}"}) for i, s in enumerate(ordered, 1)]


# --------------------------------------------------------------------------- financials


def fiscal_year_label(end: str) -> str:
    d = date.fromisoformat(end)
    # 52/53-week years ending in the first days of January belong to the prior year.
    year = d.year - 1 if d.month == 1 and d.day <= 7 else d.year
    return f"FY{year}"


def annual_frame(series: dict[str, list[dict[str, Any]]]) -> pd.DataFrame:
    """Rows = fiscal period end dates, columns = metrics (raw USD / shares)."""
    cols = {
        m: pd.Series({r["end"]: float(r["val"]) for r in rows}, dtype="float64")
        for m, rows in series.items()
        if rows and m != "shares_outstanding"
    }
    if not cols:
        return pd.DataFrame()
    df = pd.DataFrame(cols).sort_index()
    df.index.name = "end"
    return df


def compute_financials(
    series: dict[str, list[dict[str, Any]]], n_years: int = N_YEARS
) -> pd.DataFrame:
    df = annual_frame(series)
    if df.empty or "revenue" not in df:
        return pd.DataFrame()
    for c in (
        "gross_profit",
        "cost_of_revenue",
        "operating_income",
        "net_income",
        "cfo",
        "capex",
        "eps_diluted",
    ):
        if c not in df:
            df[c] = float("nan")
    df = df[df["revenue"].notna()].copy()

    df["gross_profit"] = df["gross_profit"].fillna(df["revenue"] - df["cost_of_revenue"])
    df["fcf"] = df["cfo"] - df["capex"]
    df["gross_margin"] = df["gross_profit"] / df["revenue"]
    df["operating_margin"] = df["operating_income"] / df["revenue"]
    df["net_margin"] = df["net_income"] / df["revenue"]
    df["fcf_margin"] = df["fcf"] / df["revenue"]

    # YoY growth only between consecutive fiscal years (guards against gaps in the data).
    ends = pd.to_datetime(pd.Series(df.index, index=df.index))
    gap_days = (ends - ends.shift(1)).dt.days
    consecutive = gap_days.between(300, 430)
    df["revenue_growth"] = (df["revenue"] / df["revenue"].shift(1) - 1).where(consecutive)
    df["fy"] = [fiscal_year_label(e) for e in df.index]
    return df.tail(n_years)


def revenue_cagr(df: pd.DataFrame) -> tuple[float | None, int]:
    if len(df) < 2:
        return None, 0
    first, last = df["revenue"].iloc[0], df["revenue"].iloc[-1]
    years = len(df) - 1
    if first <= 0 or pd.isna(first) or pd.isna(last):
        return None, years
    return float((last / first) ** (1 / years) - 1), years


# --------------------------------------------------------------------------- valuation


def _latest(
    series: dict[str, list[dict[str, Any]]], metric: str, on_or_before: str | None = None
) -> float | None:
    rows = series.get(metric) or []
    if on_or_before:
        rows = [r for r in rows if r["end"] <= on_or_before]
    return float(rows[-1]["val"]) if rows else None


def total_debt(series: dict[str, list[dict[str, Any]]], end: str) -> float:
    """Approximation: total long-term debt (incl. current portion) + commercial paper."""

    def at(metric: str) -> float | None:
        return next((float(r["val"]) for r in series.get(metric) or [] if r["end"] == end), None)

    ltd = at("long_term_debt")
    if ltd is None:
        nc, cur = at("long_term_debt_noncurrent"), at("long_term_debt_current")
        ltd = (nc or 0.0) + (cur or 0.0)
    return ltd + (at("commercial_paper") or 0.0)


def valuation_row(
    ticker: str, name: str, financials: dict[str, Any] | None, quote: dict[str, Any] | None
) -> dict[str, Any] | None:
    if not financials:
        return None
    series = financials["series"]
    fin = compute_financials(series, n_years=1)
    if fin.empty:
        return None
    end = str(fin.index[-1])
    revenue = float(fin["revenue"].iloc[-1])
    eps = fin["eps_diluted"].iloc[-1]
    eps = None if pd.isna(eps) else float(eps)
    cash = _latest(series, "cash", on_or_before=end) or 0.0
    debt = total_debt(series, end)

    px = quote["price"] if quote else None
    shares = _latest(series, "shares_outstanding") or _latest(series, "diluted_shares")
    mcap = (quote or {}).get("market_cap") or (px * shares if px and shares else None)
    ev = mcap + debt - cash if mcap else None
    return {
        "ticker": ticker,
        "name": name,
        "fy": fiscal_year_label(end),
        "price": px,
        "market_cap": mcap,
        "eps_diluted": eps,
        "pe": px / eps if px and eps and eps > 0 else None,
        "revenue": revenue,
        "net_debt": debt - cash,
        "ev": ev,
        "ev_revenue": ev / revenue if ev and revenue > 0 else None,
    }


# --------------------------------------------------------------------------- node


class FactBook:
    def __init__(self, ids: dict[str, str]) -> None:
        self.ids = ids
        self.facts: list[Fact] = []

    def add(self, label: str, value: str, *source_keys: str | None) -> None:
        if value == "n/a":
            return
        sids = [self.ids[k] for k in source_keys if k and k in self.ids]
        self.facts.append(
            Fact(id=f"F{len(self.facts) + 1}", label=label, value=value, source_ids=sids)
        )


def run_analysis(state: AgentState) -> dict[str, Any]:
    company = state["company"] or {}
    ticker = company.get("ticker")
    sources = assign_source_ids(state.get("sources") or [], ticker)
    ids = {s.key: s.id for s in sources if s.id}
    key_for = {(s.kind, s.about): s.key for s in sources if s.kind in ("sec_facts", "market")}
    filing_key = next((s.key for s in sources if s.kind == "sec_filing"), None)
    book = FactBook(ids)

    # ---- target financials
    fin_rows: list[dict[str, Any]] = []
    financials = state.get("financials")
    fk = key_for.get(("sec_facts", ticker))
    if financials:
        df = compute_financials(financials["series"])
        if not df.empty:
            fin_rows = df.reset_index().to_dict(orient="records")
            last = df.iloc[-1]
            fy = last["fy"]
            book.add(f"{fy} revenue", fmt.money(last["revenue"]), fk)
            book.add(f"{fy} revenue growth (YoY)", fmt.pct(last["revenue_growth"]), fk)
            book.add(f"{fy} gross margin", fmt.pct(last["gross_margin"]), fk)
            book.add(f"{fy} operating margin", fmt.pct(last["operating_margin"]), fk)
            book.add(f"{fy} net income", fmt.money(last["net_income"]), fk)
            book.add(f"{fy} free cash flow (CFO - capex)", fmt.money(last["fcf"]), fk)
            book.add(f"{fy} FCF margin", fmt.pct(last["fcf_margin"]), fk)
            cagr, yrs = revenue_cagr(df)
            if cagr is not None:
                book.add(f"Revenue CAGR {df['fy'].iloc[0]}–{fy} ({yrs} yrs)", fmt.pct(cagr), fk)
            if len(df) >= 2:
                prev = df.iloc[-2]
                book.add(f"{prev['fy']} operating margin", fmt.pct(prev["operating_margin"]), fk)

    # ---- valuation vs peers
    val_rows: list[dict[str, Any]] = []
    target_val = valuation_row(
        ticker or "", company.get("name", ""), financials, state.get("quote")
    )
    if target_val:
        val_rows.append({**target_val, "is_target": True})
    for p in state.get("peers") or []:
        r = valuation_row(p["ref"]["ticker"], p["ref"]["name"], p.get("financials"), p.get("quote"))
        if r:
            val_rows.append({**r, "is_target": False})

    peer_rows = [r for r in val_rows if not r["is_target"]]
    peer_keys = [key_for.get((k, r["ticker"])) for r in peer_rows for k in ("sec_facts", "market")]
    median_row: dict[str, Any] | None = None
    if peer_rows:
        pe_vals = [r["pe"] for r in peer_rows if r["pe"] is not None]
        evr_vals = [r["ev_revenue"] for r in peer_rows if r["ev_revenue"] is not None]
        median_row = {
            "pe": float(pd.Series(pe_vals).median()) if pe_vals else None,
            "ev_revenue": float(pd.Series(evr_vals).median()) if evr_vals else None,
        }
    if target_val:
        mk = key_for.get(("market", ticker))
        book.add(f"{ticker} share price", fmt.price(target_val["price"]), mk)
        book.add(f"{ticker} market cap", fmt.money(target_val["market_cap"]), mk, fk)
        book.add(
            f"{ticker} P/E ({target_val['fy']} diluted EPS)", fmt.mult(target_val["pe"]), mk, fk
        )
        book.add(
            f"{ticker} EV/Revenue ({target_val['fy']})", fmt.mult(target_val["ev_revenue"]), mk, fk
        )
        book.add(f"{ticker} net debt (debt - cash)", fmt.money(target_val["net_debt"]), fk)
    if median_row:
        book.add("Peer median P/E", fmt.mult(median_row["pe"]), *peer_keys)
        book.add("Peer median EV/Revenue", fmt.mult(median_row["ev_revenue"]), *peer_keys)

    return {
        "sources": [s.model_dump() for s in sources],
        "facts": [f.model_dump() for f in book.facts],
        "financials_table": fin_rows,
        "financials_source": ids.get(fk) if fk else None,
        "valuation_table": val_rows,
        "valuation_median": median_row,
        "valuation_source_ids": sorted(
            {ids[k] for k in [*peer_keys, fk, key_for.get(("market", ticker))] if k and k in ids},
            key=lambda s: int(s[1:]),
        ),
        "filing_source": ids.get(filing_key) if filing_key else None,
    }


@node("analyze")
async def analyze(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    return {"analysis": run_analysis(state)}
