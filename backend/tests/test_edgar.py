from __future__ import annotations

import httpx
import pytest
import respx

from tools import edgar
from tools.http import ToolError

TICKER_ROWS = [
    {"cik": 320193, "ticker": "AAPL", "name": "Apple Inc."},
    {"cik": 789019, "ticker": "MSFT", "name": "MICROSOFT CORP"},
    {"cik": 1652044, "ticker": "GOOGL", "name": "Alphabet Inc."},
    {"cik": 1652044, "ticker": "GOOG", "name": "Alphabet Inc."},
    {"cik": 1067983, "ticker": "BRK-B", "name": "BERKSHIRE HATHAWAY INC"},
    {"cik": 1481832, "ticker": "APLE", "name": "Apple Hospitality REIT, Inc."},
    {"cik": 111, "ticker": "AMRA", "name": "American Alpha Corp"},
    {"cik": 222, "ticker": "AMRB", "name": "American Beta Corp"},
]


# ---------------------------------------------------------------- resolution


@pytest.mark.parametrize(
    ("query", "ticker", "reason"),
    [
        ("aapl", "AAPL", "ticker"),
        ("BRK.B", "BRK-B", "ticker"),
        ("Apple", "AAPL", "exact name"),  # beats "Apple Hospitality REIT"
        ("Microsoft Corporation", "MSFT", "exact name"),
        ("alphabet", "GOOGL", "exact name"),  # share classes deduped by CIK
        ("berkshire", "BRK-B", "partial name"),
    ],
)
def test_resolve_matches(query: str, ticker: str, reason: str) -> None:
    r = edgar.resolve_from_map(query, TICKER_ROWS)
    assert r.match is not None and r.match.ticker == ticker
    assert r.reason == reason


def test_resolve_ambiguous_returns_candidates() -> None:
    r = edgar.resolve_from_map("American", TICKER_ROWS)
    assert r.match is None
    assert [c.ticker for c in r.candidates] == ["AMRA", "AMRB"]
    assert r.reason == "ambiguous name"


def test_resolve_no_match() -> None:
    r = edgar.resolve_from_map("Nonexistent Widgets", TICKER_ROWS)
    assert r.match is None and r.candidates == []


# ---------------------------------------------------------------- company facts parsing


def _fact(start: str | None, end: str, val: float, filed: str, form: str = "10-K") -> dict:
    d = {"end": end, "val": val, "filed": filed, "form": form, "accn": f"a-{filed}", "fp": "FY"}
    if start:
        d["start"] = start
    return d


FACTS = {
    "facts": {
        "us-gaap": {
            # old tag used for FY2018, new tag from FY2019 on
            "SalesRevenueNet": {
                "units": {"USD": [_fact("2017-10-01", "2018-09-29", 265.0, "2018-11-05")]}
            },
            "RevenueFromContractWithCustomerExcludingAssessedTax": {
                "units": {
                    "USD": [
                        _fact("2018-09-30", "2019-09-28", 260.0, "2019-10-31"),
                        _fact("2019-09-29", "2020-09-26", 274.0, "2020-10-30"),
                        # restated in a later 10-K -> later filing wins
                        _fact("2019-09-29", "2020-09-26", 275.0, "2021-10-29"),
                        # quarterly value inside a 10-K -> excluded (duration ~90d)
                        _fact("2020-06-28", "2020-09-26", 64.0, "2020-10-30"),
                        # 10-Q value -> excluded
                        _fact("2020-09-27", "2021-09-25", 999.0, "2021-08-01", form="10-Q"),
                    ]
                }
            },
            "CashAndCashEquivalentsAtCarryingValue": {
                "units": {"USD": [_fact(None, "2020-09-26", 38.0, "2020-10-30")]}
            },
        },
        "dei": {
            "EntityCommonStockSharesOutstanding": {
                "units": {"shares": [_fact(None, "2020-10-16", 17.0, "2020-10-30")]}
            }
        },
    }
}


def test_extract_annual_series_merges_tags_and_filters() -> None:
    s = edgar.extract_annual_series(FACTS)
    rev = {r["end"]: r["val"] for r in s["revenue"]}
    assert rev == {"2018-09-29": 265.0, "2019-09-28": 260.0, "2020-09-26": 275.0}
    assert s["cash"][0]["val"] == 38.0
    assert s["shares_outstanding"][0]["val"] == 17.0
    assert s["gross_profit"] == []


# ---------------------------------------------------------------- 10-K sections

TENK = """
Table of Contents
Item 1. Business 4
Item 1A. Risk Factors 10
Item 1B. Unresolved Staff Comments 20
Item 7. Management's Discussion and Analysis 30
Item 7A. Quantitative and Qualitative Disclosures 40
PART I
Item 1. Business
The Company designs, manufactures and markets smartphones and personal computers worldwide.
Item 1A. Risk Factors
The Company's business can be affected by adverse global economic conditions.
Lengthy explanation paragraph that follows the heading and is long enough to be body text for sure, and it keeps going on and on about economic risk details in many words to exceed the heading length limit of four hundred characters, which is how we tell headings from body paragraphs in the extracted text of the filing, so here is even more filler to make it long enough, and then some more words again for good measure.
The Company depends on component suppliers, many of which are single-source.
Item 1B. Unresolved Staff Comments
None.
Item 7. Management’s Discussion and Analysis of Financial Condition
Net sales increased during the year due to higher iPhone sales.
Item 7A. Quantitative and Qualitative Disclosures About Market Risk
"""


def test_extract_section_skips_table_of_contents() -> None:
    risks = edgar.extract_section(TENK, "risk_factors")
    assert risks.startswith("Item 1A. Risk Factors")
    assert "single-source" in risks and "Unresolved" not in risks
    assert "smartphones" in edgar.extract_section(TENK, "business")
    assert "higher iPhone sales" in edgar.extract_section(TENK, "mdna")


def test_risk_headings() -> None:
    heads = edgar.risk_headings(edgar.extract_section(TENK, "risk_factors"))
    assert heads == [
        "The Company's business can be affected by adverse global economic conditions.",
        "The Company depends on component suppliers, many of which are single-source.",
    ]


def test_html_to_text_strips_markup() -> None:
    txt = edgar.html_to_text("<html><style>x{}</style><p>Item&#160;1A.</p><div>Risk</div></html>")
    assert "Item 1A." in txt and "x{}" not in txt


# ---------------------------------------------------------------- HTTP: caching, retries, UA


@respx.mock
async def test_company_facts_cached_and_sends_user_agent() -> None:
    route = respx.get(edgar.FACTS_URL.format(cik10="0000320193")).mock(
        return_value=httpx.Response(200, json={**FACTS, "entityName": "Apple Inc."})
    )
    a = await edgar.get_company_facts(320193)
    b = await edgar.get_company_facts(320193)
    assert a == b and a["entity_name"] == "Apple Inc."
    assert route.call_count == 1  # second call served from the DB cache
    assert "tests@example.com" in route.calls[0].request.headers["User-Agent"]


@respx.mock
async def test_retries_on_503_then_succeeds() -> None:
    route = respx.get(edgar.SUBMISSIONS_URL.format(cik10="0000789019")).mock(
        side_effect=[
            httpx.Response(503),
            httpx.Response(200, json={"name": "MICROSOFT CORP", "sic": "7372", "filings": {}}),
        ]
    )
    sub = await edgar.get_submissions(789019)
    assert sub["sic"] == "7372"
    assert route.call_count == 2


@respx.mock
async def test_no_retry_on_404_and_raises_tool_error() -> None:
    route = respx.get(edgar.SUBMISSIONS_URL.format(cik10="0000000001")).mock(
        return_value=httpx.Response(404)
    )
    with pytest.raises(ToolError):
        await edgar.get_submissions(1)
    assert route.call_count == 1


@respx.mock
async def test_gives_up_after_max_retries() -> None:
    route = respx.get(edgar.SUBMISSIONS_URL.format(cik10="0000000002")).mock(
        side_effect=httpx.ConnectTimeout("boom")
    )
    with pytest.raises(ToolError):
        await edgar.get_submissions(2)
    assert route.call_count == 3  # 1 attempt + 2 retries


def _atom(ciks: list[int]) -> str:
    entries = "".join(
        f"<entry><content><company-info><cik>{c:010d}</cik></company-info></content></entry>"
        for c in ciks
    )
    return f'<?xml version="1.0"?><feed>{entries}</feed>'


@respx.mock
async def test_sic_list_paginates_until_short_page() -> None:
    route = respx.get(edgar.SIC_LIST_URL).mock(
        side_effect=[
            httpx.Response(200, text=_atom(list(range(1, 101)))),
            httpx.Response(200, text=_atom([789019, 1652044])),
        ]
    )
    ciks = await edgar.get_sic_ciks("7372")
    assert len(ciks) == 102 and route.call_count == 2


def test_rank_peer_candidates_orders_by_ticker_rank_and_excludes_self() -> None:
    peers = edgar.rank_peer_candidates(
        [1652044, 789019, 320193, 999], TICKER_ROWS, exclude_cik=320193
    )
    assert [p.ticker for p in peers] == ["MSFT", "GOOGL"]
