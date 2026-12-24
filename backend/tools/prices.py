"""Market data: yfinance (primary, unofficial) -> Nasdaq quote API (fallback).

We only take *price* and *market cap* from here. Multiples are computed in `analyze`
from price + SEC fundamentals so every ratio traces back to cited inputs.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime
from typing import Any

import httpx
from pydantic import BaseModel

from tools.cache import cached
from tools.http import ToolError, with_retries

log = logging.getLogger(__name__)
NASDAQ_URL = "https://api.nasdaq.com/api/quote/{ticker}/info"


class Quote(BaseModel):
    ticker: str
    price: float
    market_cap: float | None = None
    currency: str = "USD"
    as_of: str
    provider: str  # "yfinance" | "nasdaq"
    url: str


def _yf_sync(ticker: str) -> Quote:
    import yfinance as yf  # lazy: slow import, unofficial dependency

    t = yf.Ticker(ticker)
    fi = t.fast_info
    price = float(fi["last_price"])
    mcap = fi.get("market_cap")
    if not price or price != price:  # NaN guard
        raise ValueError("no price from yfinance")
    return Quote(
        ticker=ticker,
        price=round(price, 2),
        market_cap=float(mcap) if mcap else None,
        currency=fi.get("currency") or "USD",
        as_of=datetime.now(UTC).date().isoformat(),
        provider="yfinance",
        url=f"https://finance.yahoo.com/quote/{ticker}",
    )


async def _yfinance(ticker: str) -> Quote:
    # yfinance raises a zoo of exception types; treat any failure as retryable-then-fallback.
    async def _do() -> Quote:
        try:
            return await asyncio.to_thread(_yf_sync, ticker)
        except Exception as e:
            raise httpx.TransportError(f"yfinance: {e}") from e

    return await with_retries(_do, name="prices.yfinance")


def _money(s: str | None) -> float | None:
    if not s:
        return None
    s = re.sub(r"[^0-9.]", "", s)
    return float(s) if s else None


async def _nasdaq(ticker: str) -> Quote:
    url = NASDAQ_URL.format(ticker=ticker)

    async def _do() -> Quote:
        async with httpx.AsyncClient(
            headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
        ) as c:
            r = await c.get(url, params={"assetclass": "stocks"})
            r.raise_for_status()
            data = (r.json() or {}).get("data") or {}
            price = _money((data.get("primaryData") or {}).get("lastSalePrice"))
            if not price:
                raise ValueError("nasdaq: no price")
            return Quote(
                ticker=ticker,
                price=price,
                market_cap=None,  # computed from SEC shares in analyze
                as_of=datetime.now(UTC).date().isoformat(),
                provider="nasdaq",
                url=f"https://www.nasdaq.com/market-activity/stocks/{ticker.lower()}",
            )

    return await with_retries(_do, name="prices.nasdaq")


async def get_quote(ticker: str) -> dict[str, Any]:
    async def fetch() -> dict[str, Any]:
        errors = []
        for provider in (_yfinance, _nasdaq):
            try:
                return (await provider(ticker)).model_dump()
            except ToolError as e:
                errors.append(str(e))
                log.info("price provider failed, falling back: %s", e)
        raise ToolError("; ".join(errors))

    return await cached("prices.quote", {"ticker": ticker.upper()}, fetch)
