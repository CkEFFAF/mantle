"""Combine authorized category results with a single deadline and deterministic ranking."""

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime
from typing import Literal
from unicodedata import normalize
from uuid import UUID

from pydantic import BaseModel, Field

from mantle.core.trust import TrustLevel

type Kind = Literal["record", "memory", "message", "file", "task", "bot", "user"]
ALL_KINDS: tuple[Kind, ...] = ("record", "memory", "message", "file", "task", "bot", "user")


class SearchHit(BaseModel):
    kind: Kind
    id: UUID
    scope_id: str
    title: str
    snippet: str
    updated_at: datetime
    conversation_id: UUID | None = None
    path: str | None = None
    record_type: str | None = None
    trust: TrustLevel | None = None


class SearchReply(BaseModel):
    items: list[SearchHit]
    partial: bool = False
    timed_out: list[Kind] = Field(default_factory=list)


type Lookup = Callable[[Kind], Awaitable[list[SearchHit]]]


def _fold(text: str) -> str:
    return " ".join(normalize("NFKC", text).casefold().split())


def rank(text: str, hits: Iterable[SearchHit], limit: int) -> list[SearchHit]:
    term = _fold(text)

    def order(hit: SearchHit) -> tuple[int, float, str, int]:
        title = _fold(hit.title)
        if title == term:
            score = 4
        elif title.startswith(term):
            score = 3
        elif term in title:
            score = 2
        elif term in _fold(hit.snippet):
            score = 1
        else:
            score = 0
        return -score, -hit.updated_at.timestamp(), hit.kind, hit.id.int

    seen: set[tuple[Kind, UUID]] = set()
    result = []
    for hit in sorted(hits, key=order):
        key = hit.kind, hit.id
        if key in seen:
            continue
        seen.add(key)
        result.append(hit)
        if len(result) >= limit:
            break
    return result


# Cancellation can involve rolling back a read transaction. Keep the readers
# alive through cleanup, even when the HTTP request has already finished.
_cleaning: set[asyncio.Task[list[SearchHit]]] = set()


def _released(task: asyncio.Task[list[SearchHit]]) -> None:
    _cleaning.discard(task)
    if not task.cancelled():
        task.exception()


async def combined(
    query: str, kinds: Iterable[Kind], limit: int, lookup: Lookup, *, seconds: float = 0.225
) -> SearchReply:
    wanted = set(kinds)

    async def read(kind: Kind) -> list[SearchHit]:
        return await lookup(kind)

    pending = {kind: asyncio.create_task(read(kind)) for kind in ALL_KINDS if kind in wanted}
    if not pending:
        return SearchReply(items=[])
    try:
        done, _ = await asyncio.wait(pending.values(), timeout=seconds)
        hits = []
        timed_out = []
        for kind, task in pending.items():
            if task not in done:
                timed_out.append(kind)
                continue
            try:
                hits.extend(task.result())
            except TimeoutError:
                timed_out.append(kind)
        return SearchReply(
            items=rank(query, hits, limit), partial=bool(timed_out), timed_out=timed_out
        )
    finally:
        cleaning = []
        for task in pending.values():
            if task.done():
                _released(task)
            else:
                _cleaning.add(task)
                task.add_done_callback(_released)
                task.cancel()
                cleaning.append(task)
        if cleaning:
            await asyncio.wait(cleaning, timeout=0.010)
