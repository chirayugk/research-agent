from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from app.config import get_settings
from db.session import get_engine
from tools import edgar


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Fresh SQLite cache per test, deterministic settings, no tracing, no real keys."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'cache.db'}")
    monkeypatch.setenv("SEC_USER_AGENT_EMAIL", "tests@example.com")
    monkeypatch.setenv("TAVILY_API_KEY", "")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "")
    monkeypatch.setenv("TOOL_TIMEOUT_S", "5")
    monkeypatch.setenv("LLM_STRONG_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_FAST_PROVIDER", "ollama")
    # Never let real Google/Razorpay keys from .env reach tests.
    for key in (
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
        "RAZORPAY_KEY_ID",
        "RAZORPAY_KEY_SECRET",
        "RAZORPAY_WEBHOOK_SECRET",
        "INTERNAL_API_KEY",
    ):
        monkeypatch.setenv(key, "")
    monkeypatch.setenv("PLAN_PRICE_MINOR", "85000")
    monkeypatch.setenv("PLAN_CURRENCY", "inr")
    monkeypatch.setenv("APP_URL", "http://localhost:3000")
    get_settings.cache_clear()
    get_engine.cache_clear()
    edgar._limiter = None  # limiter holds an asyncio.Lock bound to one event loop
    yield
    get_settings.cache_clear()
    get_engine.cache_clear()


@pytest.fixture(autouse=True)
def fast_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep retry tests fast: replace exponential backoff with no wait."""
    from tenacity import wait_none

    import tools.http as http

    monkeypatch.setattr(http, "wait_exponential", lambda **_: wait_none())
