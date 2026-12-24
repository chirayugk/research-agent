"""Shared HTTP plumbing: timeouts, retries with backoff, and a simple rate limiter."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from app.config import get_settings

T = TypeVar("T")


class ToolError(RuntimeError):
    """A tool failed after retries. Nodes catch this and degrade gracefully."""


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, httpx.TransportError | asyncio.TimeoutError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code == 429 or exc.response.status_code >= 500
    return False


async def with_retries(fn: Callable[[], Awaitable[T]], *, name: str) -> T:
    """Run `fn` with a hard per-attempt timeout and up to N retries (exponential backoff)."""
    s = get_settings()
    try:
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(s.tool_max_retries + 1),
            wait=wait_exponential(multiplier=0.5, min=0.5, max=4),
            retry=retry_if_exception(_is_retryable),
            reraise=True,
        ):
            with attempt:
                return await asyncio.wait_for(fn(), timeout=s.tool_timeout_s)
    except Exception as e:
        raise ToolError(f"{name} failed: {type(e).__name__}: {e}") from e
    raise AssertionError("unreachable")


class RateLimiter:
    """Minimum interval between requests, shared across coroutines."""

    def __init__(self, max_per_second: float) -> None:
        self._interval = 1.0 / max_per_second
        self._lock = asyncio.Lock()
        self._last = 0.0

    async def wait(self) -> None:
        async with self._lock:
            delay = self._last + self._interval - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._last = time.monotonic()


async def get_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    limiter: RateLimiter | None = None,
    name: str = "http",
) -> Any:
    async def _do() -> Any:
        if limiter:
            await limiter.wait()
        async with httpx.AsyncClient(headers=headers, follow_redirects=True) as c:
            r = await c.get(url, params=params)
            r.raise_for_status()
            return r.json()

    return await with_retries(_do, name=name)


async def get_text(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    limiter: RateLimiter | None = None,
    name: str = "http",
) -> str:
    async def _do() -> str:
        if limiter:
            await limiter.wait()
        async with httpx.AsyncClient(headers=headers, follow_redirects=True) as c:
            r = await c.get(url, params=params)
            r.raise_for_status()
            return r.text

    return await with_retries(_do, name=name)


async def get_bytes(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    limiter: RateLimiter | None = None,
    name: str = "http",
) -> bytes:
    """Raw body, for documents whose charset must be sniffed by the parser (e.g. SEC HTML)."""

    async def _do() -> bytes:
        if limiter:
            await limiter.wait()
        async with httpx.AsyncClient(headers=headers, follow_redirects=True) as c:
            r = await c.get(url)
            r.raise_for_status()
            return r.content

    return await with_retries(_do, name=name)
