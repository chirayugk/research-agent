"""Graph state.

Fields written by the parallel fetch nodes use reducers (operator.add) so concurrent
updates are merged rather than overwritten.
"""

from __future__ import annotations

import hashlib
import operator
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, TypedDict

from pydantic import BaseModel, Field

SourceKind = Literal["sec_filing", "sec_facts", "market", "news"]


class Source(BaseModel):
    """A citable source. `id` (S1, S2, ...) is assigned once, in `analyze`, after fan-in.

    Parallel nodes can't safely number sources themselves (two nodes would both mint S1),
    so they identify sources by `key` (hash of URL) and `analyze` assigns stable IDs.
    """

    key: str
    id: str | None = None
    kind: SourceKind
    title: str
    url: str
    publisher: str | None = None
    published: str | None = None
    retrieved_at: str = Field(default_factory=lambda: datetime.now(UTC).date().isoformat())
    about: str | None = None  # ticker this source is about (target or a peer)

    @staticmethod
    def make(kind: SourceKind, title: str, url: str, **kw: Any) -> Source:
        key = hashlib.sha1(url.encode()).hexdigest()[:12]
        return Source(key=key, kind=kind, title=title, url=url, **kw)


class Fact(BaseModel):
    """A pre-formatted number the writer may quote verbatim, with its source IDs."""

    id: str  # F1, F2, ...
    label: str
    value: str
    source_ids: list[str]


class AgentState(TypedDict, total=False):
    # input
    query: str
    # resolve
    company: dict[str, Any] | None
    candidates: list[dict[str, Any]]
    # plan
    news_queries: list[str]
    peer_refs: list[dict[str, Any]]
    # fetch (parallel)
    financials: dict[str, Any] | None
    quote: dict[str, Any] | None
    filing: dict[str, Any] | None
    news: list[dict[str, Any]]
    peers: list[dict[str, Any]]
    sources: Annotated[list[Source], operator.add]
    errors: Annotated[list[str], operator.add]
    # analyze
    analysis: dict[str, Any]
    # write
    sections: dict[str, str]
    brief_md: str
    # accounting
    cost_usd: Annotated[float, operator.add]
    tokens: Annotated[int, operator.add]
    fix_attempts: int
