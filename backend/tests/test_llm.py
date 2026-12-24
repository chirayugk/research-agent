from __future__ import annotations

import pytest
from pydantic import SecretStr

from agent import llm
from app.config import get_settings


@pytest.fixture
def openai_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_FAST_PROVIDER", "openai")
    monkeypatch.setenv("LLM_FAST_MODEL", "gpt-4.1-mini")
    monkeypatch.setenv("LLM_STRONG_PROVIDER", "openai")
    monkeypatch.setenv("LLM_STRONG_MODEL", "gpt-4.1")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    get_settings.cache_clear()


def test_key_from_settings_reaches_the_client(
    openai_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Simulates a key that only exists in .env (Settings), not in os.environ.
    monkeypatch.setattr(get_settings(), "openai_api_key", SecretStr("sk-test-from-dotenv"))
    model = llm.get_chat_model("strong", 500)
    assert model.openai_api_key.get_secret_value() == "sk-test-from-dotenv"  # type: ignore[attr-defined]
    assert model.max_tokens == 500  # type: ignore[attr-defined]
    assert model.temperature == 0.2  # type: ignore[attr-defined]
    assert llm.config_problems() == []


def test_missing_key_is_reported(openai_env: None) -> None:
    problems = llm.config_problems()
    assert len(problems) == 2 and "OPENAI_API_KEY is empty" in problems[0]


def test_reasoning_models_get_no_temperature_and_more_output(
    openai_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_STRONG_MODEL", "gpt-5-mini")
    get_settings.cache_clear()
    monkeypatch.setattr(get_settings(), "openai_api_key", SecretStr("sk-test"))
    assert llm.is_reasoning_model("openai", "gpt-5-mini")
    assert not llm.is_reasoning_model("openai", "gpt-4.1")
    assert llm.output_allowance("strong", 900) == 3600
    model = llm.get_chat_model("strong", 3600)
    assert getattr(model, "temperature", None) in (None, 1, 1.0)


def test_ollama_needs_no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_FAST_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_STRONG_PROVIDER", "ollama")
    get_settings.cache_clear()
    assert llm.config_problems() == []
    assert llm.price_for("ollama", "anything") == (0.0, 0.0)


def test_unknown_paid_model_is_priced_conservatively() -> None:
    assert llm.price_for("openai", "some-future-model") == llm.UNKNOWN_PRICE
