"""Provider-agnostic chat models + per-run cost tracking and hard budget.

Two roles: "fast" (planning/shortlisting, cheap) and "strong" (writing). Provider and model
for each come from env, so switching OpenAI / Gemini / Groq / Ollama is config-only.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Literal, TypeVar

from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel

from app.config import get_settings

log = logging.getLogger(__name__)
Role = Literal["fast", "strong"]
M = TypeVar("M", bound=BaseModel)

# USD per 1M tokens (input, output). Check provider pricing pages; override with
# LLM_PRICES_JSON='{"model-name": [in, out]}'. Local models are free.
PRICES: dict[str, tuple[float, float]] = {
    "gpt-4.1": (2.00, 8.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-5": (1.25, 10.00),
    "gpt-5-mini": (0.25, 2.00),
    "gpt-5-nano": (0.05, 0.40),
    "o4-mini": (1.10, 4.40),
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-2.5-flash": (0.30, 2.50),
    "llama-3.1-8b-instant": (0.05, 0.08),
    "llama-3.3-70b-versatile": (0.59, 0.79),
}
# Unknown paid model: assume expensive so the budget can't be silently bypassed.
UNKNOWN_PRICE = (5.00, 15.00)


class BudgetExceeded(RuntimeError):
    pass


def price_for(provider: str, model: str) -> tuple[float, float]:
    if provider == "ollama":
        return (0.0, 0.0)
    overrides = json.loads(os.environ.get("LLM_PRICES_JSON", "{}") or "{}")
    if model in overrides:
        p = overrides[model]
        return (float(p[0]), float(p[1]))
    if model not in PRICES:
        log.warning("no price for %s/%s; assuming %s per 1M tokens", provider, model, UNKNOWN_PRICE)
    return PRICES.get(model, UNKNOWN_PRICE)


@dataclass
class CostTracker:
    """Per-run accounting + concurrency gate. Lives in config['configurable']['tracker'].

    Budget is enforced *before* each call using a worst-case estimate (input tokens +
    max output tokens). Estimates are reserved while a call is in flight so concurrent
    calls can't all pass the check and jointly overspend.
    """

    budget_usd: float
    budget_tokens: int
    max_concurrency: int = 4
    usd: float = 0.0
    tokens: int = 0
    by_node: dict[str, dict[str, float]] = field(default_factory=dict)
    _reserved_usd: float = 0.0
    _reserved_tokens: int = 0
    _sem: asyncio.Semaphore | None = None

    @property
    def sem(self) -> asyncio.Semaphore:
        if self._sem is None:
            self._sem = asyncio.Semaphore(self.max_concurrency)
        return self._sem

    def reserve(self, est_in: int, est_out: int, price: tuple[float, float]) -> tuple[float, int]:
        est_usd = (est_in * price[0] + est_out * price[1]) / 1e6
        est_tok = est_in + est_out
        if self.usd + self._reserved_usd + est_usd > self.budget_usd:
            raise BudgetExceeded(
                f"budget ${self.budget_usd:.2f} would be exceeded "
                f"(spent ${self.usd:.4f}, next call up to ${est_usd:.4f})"
            )
        if self.tokens + self._reserved_tokens + est_tok > self.budget_tokens:
            raise BudgetExceeded(
                f"token budget {self.budget_tokens} would be exceeded (used {self.tokens})"
            )
        self._reserved_usd += est_usd
        self._reserved_tokens += est_tok
        return est_usd, est_tok

    def release(self, reservation: tuple[float, int]) -> None:
        self._reserved_usd -= reservation[0]
        self._reserved_tokens -= reservation[1]

    def record(self, node: str, tin: int, tout: int, price: tuple[float, float]) -> float:
        usd = (tin * price[0] + tout * price[1]) / 1e6
        self.usd += usd
        self.tokens += tin + tout
        n = self.by_node.setdefault(node, {"usd": 0.0, "tokens": 0, "calls": 0})
        n["usd"] += usd
        n["tokens"] += tin + tout
        n["calls"] += 1
        return usd


def new_tracker() -> CostTracker:
    s = get_settings()
    conc = s.llm_max_concurrency or (1 if s.llm_strong_provider == "ollama" else 4)
    return CostTracker(s.run_budget_usd, s.run_budget_tokens, max_concurrency=conc)


def get_tracker(config: RunnableConfig | None) -> CostTracker:
    tracker = ((config or {}).get("configurable") or {}).get("tracker")
    return tracker if tracker is not None else new_tracker()  # standalone calls (tests)


def _model_spec(role: Role) -> tuple[str, str]:
    s = get_settings()
    if role == "fast":
        return s.llm_fast_provider, s.llm_fast_model
    return s.llm_strong_provider, s.llm_strong_model


KEY_ENV = {"openai": "OPENAI_API_KEY", "google_genai": "GOOGLE_API_KEY", "groq": "GROQ_API_KEY"}


def api_key_for(provider: str) -> str:
    s = get_settings()
    field = {"openai": s.openai_api_key, "google_genai": s.google_api_key, "groq": s.groq_api_key}
    secret = field.get(provider)
    return (secret.get_secret_value() if secret else "") or os.environ.get(
        KEY_ENV.get(provider, ""), ""
    )


def config_problems() -> list[str]:
    """Human-readable LLM misconfigurations (e.g. provider selected but no API key)."""
    problems = []
    for role in ("fast", "strong"):
        provider, model = _model_spec(role)  # type: ignore[arg-type]
        if provider in KEY_ENV and not api_key_for(provider):
            problems.append(
                f"LLM_{role.upper()}_PROVIDER={provider} ({model}) but {KEY_ENV[provider]} is empty"
            )
    return problems


def is_reasoning_model(provider: str, model: str) -> bool:
    return provider == "openai" and model.startswith(("gpt-5", "o1", "o3", "o4"))


def output_allowance(role: Role, max_output_tokens: int) -> int:
    """Reasoning models spend hidden reasoning tokens from the same output allowance."""
    provider, model = _model_spec(role)
    return max_output_tokens * 4 if is_reasoning_model(provider, model) else max_output_tokens


def get_chat_model(role: Role, max_output_tokens: int) -> BaseChatModel:
    s = get_settings()
    provider, model = _model_spec(role)
    kwargs: dict[str, Any] = {}
    if not is_reasoning_model(provider, model):  # reasoning models reject temperature
        kwargs["temperature"] = 0.0 if role == "fast" else 0.2
    if provider == "ollama":
        kwargs |= {
            "base_url": s.ollama_base_url,
            "num_ctx": s.ollama_num_ctx,
            "num_predict": max_output_tokens,
        }
    else:
        kwargs["max_tokens"] = max_output_tokens
        kwargs["api_key"] = api_key_for(provider) or None
    return init_chat_model(model, model_provider=provider, **kwargs)


def _usage(msg: AIMessage, messages: list[BaseMessage]) -> tuple[int, int]:
    u = getattr(msg, "usage_metadata", None) or {}
    tin = u.get("input_tokens") or sum(len(str(m.content)) for m in messages) // 4
    tout = u.get("output_tokens") or len(str(msg.content)) // 4
    return int(tin), int(tout)


@dataclass
class LLMResult:
    text: str
    usd: float
    tokens: int


async def _invoke(
    role: Role,
    messages: list[BaseMessage],
    *,
    node: str,
    config: RunnableConfig | None,
    max_output_tokens: int,
    schema: type[BaseModel] | None = None,
) -> tuple[AIMessage, Any, LLMResult]:
    tracker = get_tracker(config)
    provider, model = _model_spec(role)
    price = price_for(provider, model)
    est_in = sum(len(str(m.content)) for m in messages) // 3  # conservative chars->tokens

    max_output_tokens = output_allowance(role, max_output_tokens)
    async with tracker.sem:  # timeout starts after we get a slot, not while queued
        reservation = tracker.reserve(est_in, max_output_tokens, price)
        try:
            llm: Any = get_chat_model(role, max_output_tokens)
            if schema is not None:
                llm = llm.with_structured_output(schema, include_raw=True)
            out = await asyncio.wait_for(
                llm.ainvoke(messages, config=config), timeout=get_settings().llm_timeout_s
            )
        finally:
            tracker.release(reservation)

    raw: AIMessage = out["raw"] if schema is not None else out
    tin, tout = _usage(raw, messages)
    usd = tracker.record(node, tin, tout, price)
    return raw, out, LLMResult(text=str(raw.content), usd=usd, tokens=tin + tout)


async def call_llm(
    role: Role,
    messages: list[BaseMessage],
    *,
    node: str,
    config: RunnableConfig | None,
    max_output_tokens: int = 900,
) -> LLMResult:
    """Budget-checked, concurrency-limited, timed-out LLM call; cost recorded against `node`."""
    _, _, res = await _invoke(
        role, messages, node=node, config=config, max_output_tokens=max_output_tokens
    )
    return res


async def call_llm_structured(
    role: Role,
    messages: list[BaseMessage],
    schema: type[M],
    *,
    node: str,
    config: RunnableConfig | None,
    max_output_tokens: int = 400,
) -> tuple[M | None, LLMResult]:
    """Structured output via the provider's native mechanism; returns (parsed|None, usage)."""
    _, out, res = await _invoke(
        role,
        messages,
        node=node,
        config=config,
        max_output_tokens=max_output_tokens,
        schema=schema,
    )
    if out.get("parsing_error"):
        log.warning("%s: structured output parse error: %s", node, out["parsing_error"])
    parsed = out.get("parsed")
    return (parsed if isinstance(parsed, schema) else None), res
