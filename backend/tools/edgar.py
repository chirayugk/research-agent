"""SEC EDGAR tool: company resolution, XBRL company facts, 10-K section text, SIC peers.

All network calls: SEC User-Agent from env, global rate limit, timeout + retries, cached.
"""

from __future__ import annotations

import re
import warnings
from datetime import date
from typing import Any

from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
from pydantic import BaseModel

from app.config import get_settings
from tools.cache import cached, month_bucket
from tools.http import RateLimiter, get_bytes, get_json, get_text

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik10}.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik10}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn_nodash}/{doc}"
FILING_INDEX_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn_nodash}/"
SIC_LIST_URL = "https://www.sec.gov/cgi-bin/browse-edgar"

_limiter: RateLimiter | None = None


def _sec_limiter() -> RateLimiter:
    global _limiter
    if _limiter is None:
        _limiter = RateLimiter(get_settings().sec_max_rps)
    return _limiter


def _headers() -> dict[str, str]:
    return {"User-Agent": get_settings().sec_user_agent, "Accept-Encoding": "gzip, deflate"}


def cik10(cik: int) -> str:
    return f"{cik:010d}"


# --------------------------------------------------------------------------- models


class CompanyRef(BaseModel):
    cik: int
    ticker: str
    name: str
    rank: int  # position in SEC's ticker file (roughly market-cap order)


class ResolveResult(BaseModel):
    match: CompanyRef | None
    candidates: list[CompanyRef]
    reason: str


# --------------------------------------------------------------------------- resolution

_SUFFIXES = re.compile(
    r"\b(inc|incorporated|corp|corporation|co|company|ltd|limited|plc|llc|lp|holdings?|group|"
    r"the|class [a-c]|sa|nv|ag)\b"
)


def normalize_name(name: str) -> str:
    s = name.lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    s = _SUFFIXES.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


async def load_ticker_map() -> list[dict[str, Any]]:
    async def fetch() -> list[dict[str, Any]]:
        raw = await get_json(
            TICKERS_URL, headers=_headers(), limiter=_sec_limiter(), name="edgar.tickers"
        )
        return [
            {"cik": int(v["cik_str"]), "ticker": v["ticker"].upper(), "name": v["title"]}
            for v in raw.values()
        ]

    return await cached("edgar.tickers", {}, fetch)


def resolve_from_map(query: str, rows: list[dict[str, Any]]) -> ResolveResult:
    """Pure resolution logic (unit-tested). Ticker first, then exact name, then fuzzy."""
    q = query.strip()
    refs = [CompanyRef(rank=i, **r) for i, r in enumerate(rows)]

    tq = q.upper().replace(".", "-")
    by_ticker = [r for r in refs if r.ticker.replace(".", "-") == tq]
    if by_ticker:
        return ResolveResult(match=by_ticker[0], candidates=by_ticker[:1], reason="ticker")

    nq = normalize_name(q)
    if not nq:
        return ResolveResult(match=None, candidates=[], reason="empty query")

    def dedupe(xs: list[CompanyRef]) -> list[CompanyRef]:
        seen: set[int] = set()
        out = []
        for x in sorted(xs, key=lambda r: r.rank):
            if x.cik not in seen:
                seen.add(x.cik)
                out.append(x)
        return out

    exact = dedupe([r for r in refs if normalize_name(r.name) == nq])
    if len(exact) == 1:
        return ResolveResult(match=exact[0], candidates=exact, reason="exact name")
    if len(exact) > 1:
        return ResolveResult(match=None, candidates=exact[:5], reason="multiple exact name matches")

    words = nq.split()
    partial = dedupe(
        [
            r
            for r in refs
            if all(re.search(rf"\b{re.escape(w)}", normalize_name(r.name)) for w in words)
        ]
    )
    if len(partial) == 1:
        return ResolveResult(match=partial[0], candidates=partial, reason="partial name")
    if partial:
        return ResolveResult(match=None, candidates=partial[:5], reason="ambiguous name")
    return ResolveResult(match=None, candidates=[], reason="no match")


async def resolve_company(query: str) -> ResolveResult:
    return resolve_from_map(query, await load_ticker_map())


# --------------------------------------------------------------------------- submissions


async def get_submissions(cik: int) -> dict[str, Any]:
    url = SUBMISSIONS_URL.format(cik10=cik10(cik))

    async def fetch() -> dict[str, Any]:
        d = await get_json(
            url, headers=_headers(), limiter=_sec_limiter(), name="edgar.submissions"
        )
        rec = d.get("filings", {}).get("recent", {})
        filings = []
        for i, form in enumerate(rec.get("form", [])):
            if form in ("10-K", "10-K/A", "10-Q", "8-K", "20-F"):
                filings.append(
                    {
                        "form": form,
                        "accession": rec["accessionNumber"][i],
                        "filing_date": rec["filingDate"][i],
                        "report_date": rec["reportDate"][i],
                        "primary_document": rec["primaryDocument"][i],
                    }
                )
        return {
            "cik": cik,
            "name": d.get("name"),
            "sic": d.get("sic"),
            "sic_description": d.get("sicDescription"),
            "tickers": d.get("tickers", []),
            "exchanges": d.get("exchanges", []),
            "fiscal_year_end": d.get("fiscalYearEnd"),
            "state_of_incorporation": d.get("stateOfIncorporation"),
            "filings": filings[:60],
            "url": url,
        }

    return await cached("edgar.submissions", {"cik": cik}, fetch)


# --------------------------------------------------------------------------- company facts

# metric -> (taxonomy, candidate tags in priority order, unit, kind)
CONCEPTS: dict[str, tuple[str, list[str], str, str]] = {
    "revenue": (
        "us-gaap",
        [
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "Revenues",
            "SalesRevenueNet",
            "RevenueFromContractWithCustomerIncludingAssessedTax",
        ],
        "USD",
        "duration",
    ),
    "gross_profit": ("us-gaap", ["GrossProfit"], "USD", "duration"),
    "cost_of_revenue": (
        "us-gaap",
        ["CostOfGoodsAndServicesSold", "CostOfRevenue", "CostOfGoodsSold"],
        "USD",
        "duration",
    ),
    "operating_income": ("us-gaap", ["OperatingIncomeLoss"], "USD", "duration"),
    "net_income": ("us-gaap", ["NetIncomeLoss"], "USD", "duration"),
    "cfo": ("us-gaap", ["NetCashProvidedByUsedInOperatingActivities"], "USD", "duration"),
    "capex": (
        "us-gaap",
        ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
        "USD",
        "duration",
    ),
    "eps_diluted": ("us-gaap", ["EarningsPerShareDiluted"], "USD/shares", "duration"),
    "diluted_shares": (
        "us-gaap",
        ["WeightedAverageNumberOfDilutedSharesOutstanding"],
        "shares",
        "duration",
    ),
    "cash": (
        "us-gaap",
        [
            "CashAndCashEquivalentsAtCarryingValue",
            "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
        ],
        "USD",
        "instant",
    ),
    "long_term_debt": ("us-gaap", ["LongTermDebt"], "USD", "instant"),
    "long_term_debt_noncurrent": ("us-gaap", ["LongTermDebtNoncurrent"], "USD", "instant"),
    "long_term_debt_current": ("us-gaap", ["LongTermDebtCurrent"], "USD", "instant"),
    "commercial_paper": ("us-gaap", ["CommercialPaper"], "USD", "instant"),
    "shares_outstanding": ("dei", ["EntityCommonStockSharesOutstanding"], "shares", "instant"),
}


def _days(start: str, end: str) -> int:
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def extract_annual_series(facts: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Reduce raw companyfacts JSON to annual (10-K, full-year) values per metric.

    For each metric we merge candidate tags (companies switch tags over time), keep one
    value per period end, and prefer the most recently filed value (captures restatements).
    """
    out: dict[str, list[dict[str, Any]]] = {}
    all_facts = facts.get("facts", {})
    for metric, (tax, tags, unit, kind) in CONCEPTS.items():
        by_end: dict[str, dict[str, Any]] = {}
        for priority, tag in enumerate(tags):
            units = all_facts.get(tax, {}).get(tag, {}).get("units", {})
            for v in units.get(unit, []):
                form = v.get("form", "")
                if metric == "shares_outstanding":
                    if not form.startswith(("10-K", "10-Q")):
                        continue
                elif not form.startswith("10-K"):
                    continue
                if kind == "duration":
                    if "start" not in v or not 340 <= _days(v["start"], v["end"]) <= 380:
                        continue
                rec = {
                    "end": v["end"],
                    "val": v["val"],
                    "filed": v.get("filed"),
                    "accn": v.get("accn"),
                    "form": form,
                    "tag": tag,
                    "priority": priority,
                }
                cur = by_end.get(v["end"])
                if cur is None or _better(rec, cur):
                    by_end[v["end"]] = rec
        out[metric] = sorted(by_end.values(), key=lambda r: r["end"])
    return out


def _better(new: dict[str, Any], cur: dict[str, Any]) -> bool:
    """Prefer higher-priority tags; within a tag, the most recently filed value."""
    if new["priority"] != cur["priority"]:
        return bool(new["priority"] < cur["priority"])
    return bool((new["filed"] or "") > (cur["filed"] or ""))


async def get_company_facts(cik: int) -> dict[str, Any]:
    url = FACTS_URL.format(cik10=cik10(cik))

    async def fetch() -> dict[str, Any]:
        raw = await get_json(url, headers=_headers(), limiter=_sec_limiter(), name="edgar.facts")
        return {
            "cik": cik,
            "entity_name": raw.get("entityName"),
            "url": url,
            "series": extract_annual_series(raw),
        }

    return await cached("edgar.facts", {"cik": cik}, fetch)


# --------------------------------------------------------------------------- 10-K text

_SEP = r"[\s\.\-–—:]*"
SECTION_PATTERNS: dict[str, tuple[str, list[str]]] = {
    "business": (rf"item{_SEP}1{_SEP}business", [rf"item{_SEP}1a{_SEP}risk\s*factors"]),
    "risk_factors": (
        rf"item{_SEP}1a{_SEP}risk\s*factors",
        [
            rf"item{_SEP}1b{_SEP}unresolved",
            rf"item{_SEP}1c{_SEP}cybersecurity",
            rf"item{_SEP}2{_SEP}properties",
        ],
    ),
    "mdna": (
        rf"item{_SEP}7{_SEP}management.{{0,5}}s\s*discussion",
        [rf"item{_SEP}7a{_SEP}quantitative", rf"item{_SEP}8{_SEP}financial\s*statements"],
    ),
}
SECTION_LIMITS = {"business": 15_000, "risk_factors": 60_000, "mdna": 20_000}
# Bump when parsing logic changes: cached 10-K text is keyed by accession and never expires.
TENK_PARSER_VERSION = 3


def html_to_text(html: str | bytes) -> str:
    """Bytes in: BeautifulSoup sniffs the charset (SEC often omits it / uses cp1252)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)  # inline XBRL is XHTML
        soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "ix:header"]):
        t.decompose()
    text = soup.get_text("\n")
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text)


def extract_section(text: str, name: str) -> str:
    """Find the longest span from a start heading to the nearest following end heading.

    The table of contents produces short spans; the real section is the longest.
    """
    start_pat, end_pats = SECTION_PATTERNS[name]
    starts = [m.start() for m in re.finditer(start_pat, text, re.IGNORECASE)]
    ends = sorted(m.start() for p in end_pats for m in re.finditer(p, text, re.IGNORECASE))
    best = ""
    for s in starts:
        nxt = next((e for e in ends if e > s), None)
        if nxt is None:
            continue
        chunk = text[s:nxt]
        if len(chunk) > len(best):
            best = chunk
    return best.strip()


def risk_headings(risk_text: str, limit: int = 40) -> list[str]:
    """Risk factor headings are short standalone lines (often bold) that end with a period."""
    out: list[str] = []
    for line in risk_text.split("\n"):
        line = line.strip()
        if 50 <= len(line) <= 400 and line.endswith(".") and line[0].isupper():
            if not re.match(r"(?i)(item\s*1a|this section)", line) and line not in out:
                out.append(line)
        if len(out) >= limit:
            break
    return out


def latest_10k(submissions: dict[str, Any]) -> dict[str, Any] | None:
    return next((f for f in submissions.get("filings", []) if f["form"] == "10-K"), None)


async def get_10k_sections(cik: int, filing: dict[str, Any]) -> dict[str, Any]:
    accn_nodash = filing["accession"].replace("-", "")
    url = ARCHIVE_URL.format(cik=cik, accn_nodash=accn_nodash, doc=filing["primary_document"])

    async def fetch() -> dict[str, Any]:
        html = await get_bytes(url, headers=_headers(), limiter=_sec_limiter(), name="edgar.10k")
        text = html_to_text(html)
        sections = {k: extract_section(text, k)[:lim] for k, lim in SECTION_LIMITS.items()}
        return {
            "url": url,
            "accession": filing["accession"],
            "filing_date": filing["filing_date"],
            "report_date": filing["report_date"],
            "sections": sections,
            "risk_headings": risk_headings(sections["risk_factors"]),
        }

    # Filings are immutable: cache by accession rather than by day.
    return await cached(
        "edgar.10k", {"cik": cik, "v": TENK_PARSER_VERSION}, fetch, bucket=filing["accession"]
    )


# --------------------------------------------------------------------------- SIC peers

_CIK_RE = re.compile(r"<cik>(\d+)</cik>")


async def get_sic_ciks(sic: str, max_pages: int = 25) -> list[int]:
    async def fetch() -> list[int]:
        ciks: list[int] = []
        for page in range(max_pages):
            xml = await get_text(
                SIC_LIST_URL,
                headers=_headers(),
                params={
                    "action": "getcompany",
                    "SIC": sic,
                    "owner": "include",
                    "count": 100,
                    "start": page * 100,
                    "output": "atom",
                },
                limiter=_sec_limiter(),
                name="edgar.sic",
            )
            found = [int(c) for c in _CIK_RE.findall(xml)]
            ciks.extend(found)
            if len(found) < 100:
                break
        return ciks

    return await cached("edgar.sic", {"sic": sic}, fetch, bucket=month_bucket())


def rank_peer_candidates(
    sic_ciks: list[int], ticker_rows: list[dict[str, Any]], exclude_cik: int, limit: int = 15
) -> list[CompanyRef]:
    """Same-SIC companies that have a ticker, ordered by SEC ticker-file rank (≈ market cap)."""
    wanted = set(sic_ciks) - {exclude_cik}
    seen: set[int] = set()
    out: list[CompanyRef] = []
    for i, r in enumerate(ticker_rows):
        if r["cik"] in wanted and r["cik"] not in seen:
            seen.add(r["cik"])
            out.append(CompanyRef(rank=i, **r))
            if len(out) >= limit:
                break
    return out
