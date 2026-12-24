"""News search: Tavily (primary, needs API key) -> DuckDuckGo (fallback, no key)."""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel

from app.config import get_settings
from tools.cache import cached
from tools.http import ToolError, with_retries

log = logging.getLogger(__name__)
TAVILY_URL = "https://api.tavily.com/search"


class NewsItem(BaseModel):
    title: str
    url: str
    snippet: str = ""
    published: str | None = None  # ISO date (YYYY-MM-DD) when known
    publisher: str | None = None
    provider: str  # "tavily" | "ddg"


def _iso_date(s: str | None) -> str | None:
    if not s:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%a, %d %b %Y %H:%M:%S %Z", "%Y-%m-%d"):
        try:
            return datetime.strptime(s.replace("+00:00", "+0000"), fmt).date().isoformat()
        except ValueError:
            continue
    m = re.match(r"(\d{4}-\d{2}-\d{2})", s)
    return m.group(1) if m else None


async def _tavily(query: str, days: int, max_results: int) -> list[NewsItem]:
    key = get_settings().tavily_api_key
    if not key:
        raise ToolError("tavily: no API key configured")

    async def _do() -> list[NewsItem]:
        async with httpx.AsyncClient() as c:
            r = await c.post(
                TAVILY_URL,
                headers={"Authorization": f"Bearer {key}"},
                json={"query": query, "topic": "news", "days": days, "max_results": max_results},
            )
            r.raise_for_status()
            return [
                NewsItem(
                    title=x.get("title", ""),
                    url=x["url"],
                    snippet=(x.get("content") or "")[:600],
                    published=_iso_date(x.get("published_date")),
                    publisher=urlparse(x["url"]).netloc.removeprefix("www."),
                    provider="tavily",
                )
                for x in r.json().get("results", [])
            ]

    return await with_retries(_do, name="news.tavily")


def _ddg_sync(query: str, timelimit: str, max_results: int) -> list[dict[str, Any]]:
    from ddgs import DDGS  # imported lazily: optional at import time, slow to import

    return list(DDGS().news(query, timelimit=timelimit, max_results=max_results))


async def _ddg(query: str, days: int, max_results: int) -> list[NewsItem]:
    async def _do() -> list[NewsItem]:
        timelimit = "m" if days <= 31 else "y"
        rows = await asyncio.to_thread(_ddg_sync, query, timelimit, max_results)
        return [
            NewsItem(
                title=x.get("title", ""),
                url=x["url"],
                snippet=(x.get("body") or "")[:600],
                published=_iso_date(x.get("date")),
                publisher=x.get("source"),
                provider="ddg",
            )
            for x in rows
            if x.get("url")
        ]

    return await with_retries(_do, name="news.ddg")


def filter_recent(
    items: list[NewsItem], days: int, today: datetime | None = None
) -> list[NewsItem]:
    """Drop items older than `days` (items with unknown dates are kept) and dedupe."""
    cutoff = ((today or datetime.now(UTC)) - timedelta(days=days)).date().isoformat()
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    out = []
    for it in items:
        tkey = re.sub(r"\W+", " ", it.title.lower()).strip()
        if it.url in seen_urls or tkey in seen_titles:
            continue
        if it.published and it.published < cutoff:
            continue
        seen_urls.add(it.url)
        seen_titles.add(tkey)
        out.append(it)
    return out


async def search_news(query: str, days: int = 90, max_results: int = 10) -> list[dict[str, Any]]:
    """Primary -> fallback. Raises ToolError only if every provider fails."""

    async def fetch() -> list[dict[str, Any]]:
        errors = []
        for provider in (_tavily, _ddg):
            try:
                items = await provider(query, days, max_results)
                if items:
                    return [i.model_dump() for i in filter_recent(items, days)]
            except ToolError as e:
                errors.append(str(e))
                log.info("news provider failed, falling back: %s", e)
        raise ToolError("; ".join(errors) or "no news results")

    return await cached("news.search", {"q": query, "days": days, "n": max_results}, fetch)


def is_relevant(item: NewsItem, company_name: str, ticker: str) -> bool:
    """Cheap code-level relevance gate: the company (or ticker) must appear in title/snippet.

    Uses the full normalized name, or its first word when distinctive (>= 5 chars,
    e.g. "apple", "microsoft"), or the ticker as an upper-case whole word.
    """
    from tools.edgar import normalize_name  # local import keeps tools loosely coupled

    text = f"{item.title} {item.snippet}"
    low = text.lower()
    name = normalize_name(company_name)
    first = name.split()[0] if name else ""
    if name and re.search(rf"\b{re.escape(name)}\b", low):
        return True
    if len(first) >= 5 and re.search(rf"\b{re.escape(first)}", low):
        return True
    return bool(re.search(rf"(?<![A-Za-z]){re.escape(ticker.upper())}(?![A-Za-z])", text))
