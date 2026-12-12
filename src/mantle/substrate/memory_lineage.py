"""Serialize and append memory snapshots inside the caller's data transaction."""

import json
from datetime import datetime
from typing import cast
from uuid import UUID

from pydantic import TypeAdapter

from mantle.core.protocol import JsonObject

from .database import Connection
from .memory_protocol import MemoryItem
from .memory_writer_protocol import LineageOperation

_INSERT = """
    INSERT INTO public.memory_lineage
      (owner_kind, owner_id, id, memory_id, op, before, after, actor, episode_id, evidence, created_at)
    VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7::jsonb, $8::jsonb, $9, $10::jsonb, $11)
"""
_SNAPSHOT = TypeAdapter(MemoryItem)


def snapshot(item: MemoryItem, replacement: MemoryItem | None = None) -> JsonObject:
    raw = cast(JsonObject, _SNAPSHOT.dump_python(item, mode="json"))
    if replacement is not None:
        raw["replacement"] = _SNAPSHOT.dump_python(replacement, mode="json")
    return raw


def load_snapshot(raw: object) -> MemoryItem:
    value = json.loads(raw) if isinstance(raw, str) else raw
    return _SNAPSHOT.validate_python(value)


async def append_lineage(
    conn: Connection,
    lineage_id: UUID,
    item: MemoryItem,
    operation: LineageOperation,
    before: JsonObject | None,
    after: JsonObject,
    actor: JsonObject,
    now: datetime,
    *,
    episode_id: UUID | None = None,
    evidence: tuple[JsonObject, ...] = (),
) -> None:
    await conn.execute(
        _INSERT,
        item.owner.kind,
        item.owner.id,
        lineage_id,
        item.id,
        operation,
        before,
        after,
        actor,
        episode_id,
        list(evidence),
        now,
    )
