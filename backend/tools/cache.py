"""Postgres-backed cache for tool results, keyed by (tool, args_hash, date_bucket).

Cache failures never break a run: if the DB is down we log and fetch live.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, TypeVar

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from db.models import ToolCache
from db.session import get_sessionmaker

log = logging.getLogger(__name__)
T = TypeVar("T")


def args_hash(args: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(args, sort_keys=True, default=str).encode()).hexdigest()


def today_bucket() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def month_bucket() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


def _get(tool: str, h: str, bucket: str) -> Any | None:
    with get_sessionmaker()() as s:
        row = s.scalar(
            select(ToolCache).where(
                ToolCache.tool == tool, ToolCache.args_hash == h, ToolCache.date_bucket == bucket
            )
        )
        return None if row is None else row.payload


def _put(tool: str, h: str, bucket: str, args: dict[str, Any], payload: Any) -> None:
    with get_sessionmaker()() as s:
        s.add(ToolCache(tool=tool, args_hash=h, date_bucket=bucket, args=args, payload=payload))
        try:
            s.commit()
        except IntegrityError:  # concurrent writer won the race; fine
            s.rollback()


async def cached(
    tool: str,
    args: dict[str, Any],
    fetch: Callable[[], Awaitable[T]],
    bucket: str | None = None,
) -> T:
    """Return the cached JSON payload for this call, or run `fetch` and store it.

    `fetch` must return something JSON-serialisable.
    """
    bucket = bucket or today_bucket()
    h = args_hash(args)
    try:
        hit = await asyncio.to_thread(_get, tool, h, bucket)
        if hit is not None:
            log.debug("cache hit %s %s", tool, args)
            return hit  # type: ignore[no-any-return]
    except SQLAlchemyError as e:
        log.warning("cache read failed for %s: %s", tool, e)

    result = await fetch()
    try:
        await asyncio.to_thread(_put, tool, h, bucket, args, result)
    except (SQLAlchemyError, TypeError) as e:
        log.warning("cache write failed for %s: %s", tool, e)
    return result
