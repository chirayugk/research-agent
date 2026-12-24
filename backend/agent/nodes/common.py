from __future__ import annotations

import functools
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from langchain_core.runnables import RunnableConfig

from agent.llm import get_tracker
from agent.state import AgentState

log = logging.getLogger("agent")
NodeFn = Callable[[AgentState, RunnableConfig], Awaitable[dict[str, Any]]]


def node(name: str, *, swallow_errors: bool = False) -> Callable[[NodeFn], NodeFn]:
    """Log timing, attribute LLM cost to state, and (for fetch nodes) degrade on failure."""

    def deco(fn: NodeFn) -> NodeFn:
        @functools.wraps(fn)
        async def wrapper(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
            tracker = get_tracker(config)
            usd0, tok0 = tracker.usd, tracker.tokens
            t0 = time.perf_counter()
            try:
                out = await fn(state, config)
            except Exception as e:
                if not swallow_errors:
                    raise
                log.exception("%s failed", name)
                out = {"errors": [f"{name}: {type(e).__name__}: {e}"]}
            dt = time.perf_counter() - t0
            d_usd, d_tok = tracker.usd - usd0, tracker.tokens - tok0
            log.info("node %-18s %6.2fs  $%.4f  %d tok", name, dt, d_usd, d_tok)
            if d_usd or d_tok:
                out = {**out, "cost_usd": d_usd, "tokens": d_tok}
            return out

        return wrapper

    return deco
