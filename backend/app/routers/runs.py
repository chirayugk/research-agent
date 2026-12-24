from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, status
from sqlalchemy import select
from sse_starlette.sse import EventSourceResponse

from app.credits import try_spend
from app.deps import DB, CurrentUser
from app.runs import TERMINAL, manager
from app.schemas import RunCreate, RunDetail, RunSummary
from db.models import Run, User

router = APIRouter(prefix="/api/runs", tags=["runs"])


def get_owned_run(db: DB, run_id: str, user: User) -> Run:
    """Owner or admin only. Others get 404 (not 403) so run IDs can't be probed."""
    run = db.get(Run, run_id)
    if run is None or (run.user_id != user.id and user.role != "admin"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found")
    return run


@router.post("", response_model=RunSummary, status_code=status.HTTP_202_ACCEPTED)
async def create_run(body: RunCreate, user: CurrentUser, db: DB) -> Run:
    charged = user.role != "admin"  # admins are unlimited
    if charged and not try_spend(db, user.id):
        db.rollback()
        # 402 tells the web app to show the upgrade dialog.
        raise HTTPException(
            status.HTTP_402_PAYMENT_REQUIRED,
            "You've used your free brief. Buy a pack to research more companies.",
        )
    run = Run(user_id=user.id, query=body.query, status="queued", charged=charged)
    db.add(run)
    db.commit()
    manager.start(run.id, run.query)
    return run


@router.get("", response_model=list[RunSummary])
def list_runs(
    user: CurrentUser,
    db: DB,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[Run]:
    q = (
        select(Run)
        .where(Run.user_id == user.id)
        .order_by(Run.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.scalars(q))


@router.get("/{run_id}", response_model=RunDetail)
def get_run(run_id: str, user: CurrentUser, db: DB) -> Run:
    return get_owned_run(db, run_id, user)


@router.delete("/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_run(run_id: str, user: CurrentUser, db: DB) -> None:
    run = get_owned_run(db, run_id, user)
    if run.status not in TERMINAL:
        raise HTTPException(status.HTTP_409_CONFLICT, "Run is still in progress")
    db.delete(run)
    db.commit()


@router.get("/{run_id}/events")
async def run_events(
    run_id: str, request: Request, user: CurrentUser, db: DB
) -> EventSourceResponse:
    """Server-Sent Events: replay + live progress. Ends with a `status` event (terminal)."""
    run = get_owned_run(db, run_id, user)
    status_now, error = run.status, run.error
    db.close()  # don't hold a DB connection for the life of the stream

    async def gen() -> AsyncIterator[dict[str, Any]]:
        bus = manager.bus(run_id)
        if bus is None:  # finished long ago (or interrupted): just report the final status
            yield {
                "event": "status",
                "data": json.dumps({"type": "status", "status": status_now, "error": error}),
            }
            return
        async for ev in bus.follow():
            if await request.is_disconnected():
                return
            yield {"event": ev["type"], "data": json.dumps(ev)}

    return EventSourceResponse(gen(), ping=15)
