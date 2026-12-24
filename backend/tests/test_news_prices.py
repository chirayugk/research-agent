from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import respx

from tools import news, prices
from tools.http import ToolError


def _ddg_rows() -> list[dict[str, Any]]:
    today = datetime.now(UTC).date().isoformat()
    return [
        {
            "title": "Apple beats estimates",
            "url": "https://x.com/1",
            "body": "Apple Q4",
            "date": today,
            "source": "X",
        },
        {
            "title": "Apple beats estimates!",
            "url": "https://y.com/1",
            "body": "dup title",
            "date": today,
            "source": "Y",
        },
        {
            "title": "Old Apple story",
            "url": "https://x.com/old",
            "body": "",
            "date": "2001-01-01",
            "source": "X",
        },
    ]


async def test_news_falls_back_to_ddg_without_tavily_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(news, "_ddg_sync", lambda q, t, n: _ddg_rows())
    items = await news.search_news("Apple")
    assert [i["url"] for i in items] == ["https://x.com/1"]  # dup title + stale item dropped
    assert items[0]["provider"] == "ddg"


@respx.mock
async def test_news_tavily_5xx_retries_then_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    from app.config import get_settings

    get_settings.cache_clear()
    route = respx.post(news.TAVILY_URL).mock(return_value=httpx.Response(502))
    monkeypatch.setattr(news, "_ddg_sync", lambda q, t, n: _ddg_rows()[:1])
    items = await news.search_news("Apple")
    assert route.call_count == 3
    assert items[0]["provider"] == "ddg"
    assert route.calls[0].request.headers["Authorization"] == "Bearer test-key"


@respx.mock
async def test_news_tavily_success(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    from app.config import get_settings

    get_settings.cache_clear()
    respx.post(news.TAVILY_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "T",
                        "url": "https://www.reuters.com/a",
                        "content": "c",
                        "published_date": "Mon, 07 Dec 2026 10:00:00 GMT",
                    }
                ]
            },
        )
    )
    items = await news.search_news("Apple")
    assert items[0]["publisher"] == "reuters.com"
    assert items[0]["published"] == "2026-12-07"


async def test_news_all_providers_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_: Any) -> list[dict[str, Any]]:
        raise RuntimeError("ddg down")

    monkeypatch.setattr(news, "_ddg_sync", boom)
    with pytest.raises(ToolError):
        await news.search_news("Apple")


def test_is_relevant() -> None:
    mk = lambda t: news.NewsItem(title=t, url="u", provider="ddg")  # noqa: E731
    assert news.is_relevant(mk("Apple unveils new chip"), "Apple Inc.", "AAPL")
    assert news.is_relevant(mk("Why AAPL fell today"), "Apple Inc.", "AAPL")
    assert not news.is_relevant(mk("OpenAI opens China office"), "Apple Inc.", "AAPL")
    assert not news.is_relevant(mk("Pineapple prices soar"), "Apple Inc.", "AAPL")
    assert news.is_relevant(
        mk("Super Micro Computer shares jump"), "Super Micro Computer, Inc.", "SMCI"
    )


# ---------------------------------------------------------------- prices


@respx.mock
async def test_price_falls_back_to_nasdaq(monkeypatch: pytest.MonkeyPatch) -> None:
    def yf_fail(_: str) -> prices.Quote:
        raise KeyError("yahoo changed its API again")

    monkeypatch.setattr(prices, "_yf_sync", yf_fail)
    respx.get(prices.NASDAQ_URL.format(ticker="AAPL")).mock(
        return_value=httpx.Response(
            200, json={"data": {"primaryData": {"lastSalePrice": "$1,234.50"}}}
        )
    )
    q = await prices.get_quote("AAPL")
    assert q["provider"] == "nasdaq" and q["price"] == 1234.50 and q["market_cap"] is None


async def test_price_yfinance_primary(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def yf_ok(t: str) -> prices.Quote:
        calls.append(t)
        return prices.Quote(
            ticker=t, price=10.0, market_cap=1e9, as_of="2026-12-14", provider="yfinance", url="u"
        )

    monkeypatch.setattr(prices, "_yf_sync", yf_ok)
    q1 = await prices.get_quote("msft")
    q2 = await prices.get_quote("MSFT")  # cache key normalises case
    assert q1 == q2 and q1["provider"] == "yfinance" and calls == ["msft"]


@respx.mock
async def test_price_all_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prices, "_yf_sync", lambda t: (_ for _ in ()).throw(ValueError("x")))
    respx.get(prices.NASDAQ_URL.format(ticker="ZZZZ")).mock(
        return_value=httpx.Response(200, json={"data": None})
    )
    with pytest.raises(ToolError):
        await prices.get_quote("ZZZZ")
