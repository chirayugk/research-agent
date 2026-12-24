"""Background execution of research runs + live event fan-out for SSE.

Design: runs execute as asyncio tasks inside the API process, capped by a semaphore.
Events are buffered per run so a client that connects late (or refreshes the page)
replays everything so far, then follows live. Final results are persisted to Postgres;
the in-memory buffer is dropped a few minutes after completion.

Scaling note: with several API instances, move execution to a worker queue
(e.g. arq/Celery) and the event bus to Redis pub/sub; the HTTP contract stays the same.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update

from agent.llm import BudgetExceeded, new_tracker
from agent.stream import stream_run
from agent.tracing import finish_trace, get_callbacks
from app.config import get_settings
from app.credits import refund_run
from db.models import Run
from db.session import get_sessionmaker

log = logging.getLogger(__name__)
TERMINAL = {"succeeded", "failed", "needs_input"}
BUFFER_TTL_S = 600


@dataclass
class RunBus:
    events: list[dict[str, Any]] = field(default_factory=list)
    done: bool = False
    _cond: asyncio.Condition = field(default_factory=asyncio.Condition)

    async def publish(self, ev: dict[str, Any]) -> None:
        async with self._cond:
            self.events.append(ev)
            self._cond.notify_all()

    async def close(self) -> None:
        async with self._cond:
            self.done = True
            self._cond.notify_all()

    async def follow(self) -> AsyncIterator[dict[str, Any]]:
        i = 0
        while True:
            async with self._cond:
                await self._cond.wait_for(lambda i=i: i < len(self.events) or self.done)
                batch = self.events[i:]
                finished = self.done
            for ev in batch:
                yield ev
            i += len(batch)
            if finished and i >= len(self.events):
                return


# Outcomes that don't cost the user a credit: nothing useful was produced.
REFUNDED = {"failed", "needs_input"}


def _update_run(run_id: str, **values: Any) -> None:
    with get_sessionmaker()() as s:
        s.execute(update(Run).where(Run.id == run_id).values(**values))
        if values.get("status") in REFUNDED:
            user_id = s.scalar(select(Run.user_id).where(Run.id == run_id))
            if user_id:
                refund_run(s, run_id, user_id)
        s.commit()


def summarize_result(state: dict[str, Any]) -> tuple[str, dict[str, Any], str | None]:
    """Map final graph state -> (status, result json, error)."""
    company = state.get("company")
    errors = state.get("errors") or []
    if not company:
        cands = state.get("candidates") or []
        if cands:
            return "needs_input", {"candidates": cands, "errors": errors}, None
        return (
            "failed",
            {"errors": errors},
            "Could not find a US-listed company matching that query.",
        )
    analysis = state.get("analysis") or {}
    return (
        "succeeded" if state.get("brief_md") else "failed",
        {
            "sources": analysis.get("sources") or [],
            "errors": errors,
            "company": company,
            "peers": [p["ref"]["ticker"] for p in state.get("peers") or []],
        },
        None if state.get("brief_md") else "The brief could not be generated.",
    )


class RunManager:
    def __init__(self) -> None:
        self._buses: dict[str, RunBus] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._sem: asyncio.Semaphore | None = None

    @property
    def sem(self) -> asyncio.Semaphore:
        if self._sem is None:
            self._sem = asyncio.Semaphore(get_settings().max_concurrent_runs)
        return self._sem

    def bus(self, run_id: str) -> RunBus | None:
        return self._buses.get(run_id)

    def start(self, run_id: str, query: str) -> None:
        self._buses[run_id] = RunBus()
        task = asyncio.create_task(self._execute(run_id, query), name=f"run:{run_id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _execute(self, run_id: str, query: str) -> None:
        bus = self._buses[run_id]
        await bus.publish({"type": "status", "status": "queued"})
        async with self.sem:
            t0 = time.perf_counter()
            await asyncio.to_thread(_update_run, run_id, status="running")
            await bus.publish({"type": "status", "status": "running"})
            tracker = new_tracker()
            callbacks = get_callbacks()
            state: dict[str, Any] = {}
            try:
                async for ev in stream_run(query, tracker, callbacks):
                    if ev["type"] == "final":
                        state = ev["state"]
                    else:
                        await bus.publish(ev)
                status, result, error = summarize_result(state)
            except BudgetExceeded as e:
                status, result, error = "failed", {}, f"Run budget exceeded: {e}"
            except Exception as e:  # never let a run crash the server
                log.exception("run %s crashed", run_id)
                status, result, error = "failed", {}, f"Internal error ({type(e).__name__})"
            elapsed = time.perf_counter() - t0
            finish_trace(callbacks, tracker, elapsed)
            company = state.get("company") or {}
            await asyncio.to_thread(
                _update_run,
                run_id,
                status=status,
                brief_md=state.get("brief_md"),
                result=result,
                error=error,
                ticker=company.get("ticker"),
                company_name=company.get("name"),
                cost_usd=round(tracker.usd, 6),
                tokens=tracker.tokens,
                elapsed_s=round(elapsed, 2),
                finished_at=datetime.now(UTC),
            )
            await bus.publish({"type": "status", "status": status, "error": error})
            await bus.close()
            asyncio.get_running_loop().call_later(BUFFER_TTL_S, self._buses.pop, run_id, None)

    async def shutdown(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)


def fail_interrupted_runs() -> int:
    """On startup: runs left queued/running by a previous process can never finish."""
    with get_sessionmaker()() as s:
        stuck = s.execute(
            select(Run.id, Run.user_id).where(Run.status.in_(["queued", "running"]))
        ).all()
        for run_id, user_id in stuck:
            s.execute(
                update(Run)
                .where(Run.id == run_id)
                .values(
                    status="failed",
                    error="Interrupted by a server restart. Please run it again.",
                    finished_at=datetime.now(UTC),
                )
            )
            refund_run(s, run_id, user_id)
        s.commit()
        return len(stuck)


manager = RunManager()
