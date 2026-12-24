"""Langfuse wiring. Optional: with no keys configured, tracing is a no-op.

The LangChain CallbackHandler traces every graph node (as a span) and every LLM call
(as a generation with token usage). Our own CostTracker totals are attached as scores so
per-node and per-run cost are visible even for models Langfuse has no price for.
"""

from __future__ import annotations

import logging
from typing import Any

from agent.llm import CostTracker
from app.config import get_settings

log = logging.getLogger(__name__)


def get_callbacks() -> list[Any]:
    s = get_settings()
    if not s.langfuse_enabled:
        return []
    try:
        from langfuse import Langfuse
        from langfuse.langchain import CallbackHandler

        Langfuse(
            public_key=s.langfuse_public_key, secret_key=s.langfuse_secret_key, host=s.langfuse_host
        )
        return [CallbackHandler()]
    except Exception as e:  # tracing must never break a run
        log.warning("langfuse disabled: %s", e)
        return []


def finish_trace(callbacks: list[Any], tracker: CostTracker, elapsed_s: float) -> str | None:
    """Attach cost scores to the trace and flush. Returns the trace id if any."""
    if not callbacks:
        return None
    try:
        from langfuse import get_client

        handler = callbacks[0]
        trace_id = getattr(handler, "last_trace_id", None)
        client = get_client()
        if trace_id:
            client.create_score(trace_id=trace_id, name="cost_usd", value=round(tracker.usd, 6))
            client.create_score(trace_id=trace_id, name="latency_s", value=round(elapsed_s, 2))
            for node, n in tracker.by_node.items():
                client.create_score(
                    trace_id=trace_id, name=f"cost_usd.{node}", value=round(n["usd"], 6)
                )
        client.flush()
        return str(trace_id) if trace_id else None
    except Exception as e:
        log.warning("langfuse finish failed: %s", e)
        return None
