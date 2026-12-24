"""Deterministic Markdown rendering for the code-owned parts of the brief."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from agent import fmt

SECTION_TITLES = {
    "snapshot": "1. Company snapshot",
    "financials": "2. Financials",
    "valuation": "3. Valuation vs peers",
    "developments": "4. Top developments (last 90 days)",
    "bull_bear": "5. Bull case / Bear case",
    "risks": "6. Key risks",
    "sources": "7. Sources",
}


def unavailable(reason: str) -> str:
    return f"_Section unavailable: {reason}._"


def financials_table(a: dict[str, Any]) -> str:
    rows = a.get("financials_table") or []
    if not rows:
        return unavailable("SEC financial data could not be retrieved")
    sid = a.get("financials_source")
    header = "| Fiscal year | Revenue | YoY growth | Gross margin | Operating margin | Net income | Free cash flow | FCF margin |"
    lines = [header, "|---|--:|--:|--:|--:|--:|--:|--:|"]
    for r in rows:
        lines.append(
            f"| {r['fy']} (ended {r['end']}) | {fmt.money(r['revenue'])} | {fmt.pct(r['revenue_growth'])} | "
            f"{fmt.pct(r['gross_margin'])} | {fmt.pct(r['operating_margin'])} | "
            f"{fmt.money(r['net_income'])} | {fmt.money(r['fcf'])} | {fmt.pct(r['fcf_margin'])} |"
        )
    cite = f" [{sid}]" if sid else ""
    lines.append("")
    lines.append(
        f"_Source: annual 10-K XBRL data{cite}. Free cash flow = operating cash flow − capital "
        "expenditures. Ratios computed by the agent from reported values._"
    )
    return "\n".join(lines)


def valuation_table(a: dict[str, Any]) -> str:
    rows = a.get("valuation_table") or []
    if not rows:
        return unavailable("price or fundamentals data could not be retrieved")
    lines = [
        "| Company | Price | Market cap | P/E | EV/Revenue | Fundamentals basis |",
        "|---|--:|--:|--:|--:|---|",
    ]
    for r in rows:
        name = (
            f"**{r['name']} ({r['ticker']})**" if r["is_target"] else f"{r['name']} ({r['ticker']})"
        )
        lines.append(
            f"| {name} | {fmt.price(r['price'])} | {fmt.money(r['market_cap'])} | {fmt.mult(r['pe'])} | "
            f"{fmt.mult(r['ev_revenue'])} | {r['fy']} 10-K |"
        )
    med = a.get("valuation_median")
    if med:
        lines.append(
            f"| _Peer median_ | | | {fmt.mult(med['pe'])} | {fmt.mult(med['ev_revenue'])} | |"
        )

    target = next((r for r in rows if r["is_target"]), None)
    sids = " ".join(f"[{s}]" for s in a.get("valuation_source_ids") or [])
    note = ""
    if target and med and target["pe"] and med["pe"]:
        rel = "above" if target["pe"] > med["pe"] else "below"
        note = (
            f"\n\n{target['ticker']} trades at {fmt.mult(target['pe'])} trailing fiscal-year earnings, "
            f"{rel} the peer median of {fmt.mult(med['pe'])}; EV/Revenue is "
            f"{fmt.mult(target['ev_revenue'])} vs {fmt.mult(med['ev_revenue'])}. {sids}"
        )
    lines.append("")
    lines.append(
        "_P/E = current price ÷ latest fiscal-year diluted EPS. EV = market cap + total debt "
        f"(incl. commercial paper) − cash. Peers share the company's SEC SIC code. Sources: {sids}_"
    )
    return "\n".join(lines) + note


def sources_list(a: dict[str, Any]) -> str:
    out = []
    for s in a.get("sources") or []:
        meta = ", ".join(x for x in (s.get("publisher"), s.get("published")) if x)
        url = s["url"].split("#")[0]
        out.append(f"- **[{s['id']}]** {s['title']}{f' ({meta})' if meta else ''} — <{url}>")
    return "\n".join(out) or "_No sources._"


def assemble(
    company: dict[str, Any], sections: dict[str, str], a: dict[str, Any], errors: list[str]
) -> str:
    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    parts = [
        f"# {company['name']} ({company['ticker']}) — Investment Brief",
        f"_Generated {now} by an automated research agent. Industry: "
        f"{company.get('sic_description') or 'n/a'} (SIC {company.get('sic') or 'n/a'}). "
        "Not investment advice; no ratings or price targets._",
    ]
    if errors:
        parts.append(
            "> **Data availability notes:** "
            + "; ".join(e if len(e) < 160 else e[:157] + "..." for e in errors)
        )
    body = {
        **sections,
        "financials": financials_table(a),
        "valuation": valuation_table(a),
        "sources": sources_list(a),
    }
    for key, title in SECTION_TITLES.items():
        parts.append(f"## {title}\n\n{body.get(key) or unavailable('not generated')}")
    return "\n\n".join(parts) + "\n"
