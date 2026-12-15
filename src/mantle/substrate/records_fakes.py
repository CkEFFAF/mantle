"""In-memory records with the PostgreSQL visibility, write and query rules."""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import content_trust, derive

from .events_fakes import InMemoryEventLog, _MemoryUnitOfWork
from .memory_protocol import tokens
from .protocol import UnitOfWork
from .records_protocol import (
    PROJECT_TYPE,
    REL,
    InvalidRecord,
    Predicate,
    Record,
    RecordConflict,
    RecordDraft,
    RecordForbidden,
    RecordLink,
    RecordNotFound,
    RecordQuery,
    RecordVersion,
    Trust,
    actor_json,
    jsonpath_filter,
    record_event,
    validate_body,
)
from .scopes_protocol import ScopeStore, can_read, can_write

_MISSING = object()


def _lookup(body: JsonObject, path: list[str]) -> object:
    current: object = body
    for key in path:
        if not isinstance(current, dict) or key not in current:
            return _MISSING
        current = current[key]
    return current


def _compare(left: object, op: str, right: object) -> bool:
    if left is _MISSING:
        return False
    if op == "eq":
        return (
            type(left) is type(right)
            and left == right
            or (
                isinstance(left, int | float)
                and isinstance(right, int | float)
                and not isinstance(left, bool)
                and not isinstance(right, bool)
                and left == right
            )
        )
    if op == "ne":
        return not _compare(left, "eq", right) and (
            left is None
            or right is None
            or type(left) is type(right)
            or (isinstance(left, int | float) and isinstance(right, int | float))
        )
    comparable = (isinstance(left, str) and isinstance(right, str)) or (
        isinstance(left, int | float)
        and isinstance(right, int | float)
        and not isinstance(left, bool)
        and not isinstance(right, bool)
    )
    if not comparable:
        return False
    if op == "lt":
        return bool(left < right)  # type: ignore[operator]
    if op == "le":
        return bool(left <= right)  # type: ignore[operator]
    if op == "gt":
        return bool(left > right)  # type: ignore[operator]
    return bool(left >= right)  # type: ignore[operator]


def matches(body: JsonObject, predicates: Sequence[Predicate]) -> bool:
    """The fake's reading of the jsonpath filter the PostgreSQL store sends."""
    for predicate in predicates:
        value = _lookup(body, predicate.path)
        if predicate.op == "exists":
            ok = value is not _MISSING
        elif predicate.op == "contains":
            ok = isinstance(value, list) and any(
                _compare(item, "eq", predicate.value) for item in value
            )
        elif predicate.op == "in":
            options = predicate.value if isinstance(predicate.value, list) else []
            ok = any(_compare(value, "eq", option) for option in options)
        else:
            ok = _compare(value, predicate.op, predicate.value)
        if not ok:
            return False
    return True


def _words(record: Record) -> set[str]:
    strings = [record.title]
    stack: list[object] = [record.body]
    while stack:
        value = stack.pop()
        if isinstance(value, str):
            strings.append(value)
        elif isinstance(value, dict):
            stack.extend(value.values())
        elif isinstance(value, list):
            stack.extend(value)
    return tokens(" ".join(strings))


def _text_matches(record: Record, text: str) -> bool:
    wanted = tokens(text)
    return bool(wanted) and wanted <= _words(record)


class InMemoryRecordStore:
    def __init__(self, events: InMemoryEventLog, scopes: ScopeStore) -> None:
        self._events = events
        self._scopes = scopes
        self._records: dict[UUID, Record] = {}
        self._versions: dict[UUID, list[RecordVersion]] = {}
        self._links: dict[tuple[UUID, str, UUID], datetime] = {}

    @asynccontextmanager
    async def _work(
        self, ctx: TenantContext, work: UnitOfWork | None
    ) -> AsyncIterator[_MemoryUnitOfWork]:
        if work is not None:
            yield self._events._check_unit(ctx, work)
        else:
            async with self._events._unit_of_work(ctx) as unit:
                yield unit

    def _visible(self, ctx: TenantContext, record_id: UUID) -> Record:
        record = self._records.get(record_id)
        if record is None or not can_read(ctx, record.owner):
            raise RecordNotFound
        return record

    def _project(self, ctx: TenantContext, scope_id: str) -> Record:
        for record in self._records.values():
            if record.scope_id == scope_id and record.type == PROJECT_TYPE:
                return self._visible(ctx, record.id)
        raise RecordNotFound

    def _writable(self, ctx: TenantContext, record_id: UUID) -> Record:
        record = self._visible(ctx, record_id)
        if not can_write(ctx, record.owner):
            raise RecordForbidden
        return record

    async def create(
        self,
        ctx: TenantContext,
        draft: RecordDraft,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Record:
        version, title, body = validate_body(draft.type, draft.body)
        async with self._work(ctx, work) as unit:
            scope = await self._scopes.get(ctx, draft.scope_id)
            if scope is None:
                raise RecordNotFound
            if not can_write(ctx, scope.owner):
                raise RecordForbidden
            if scope.status != "active":
                raise InvalidRecord
            if draft.type == PROJECT_TYPE and scope.kind != "project":
                raise InvalidRecord
            if draft.id in self._records or (
                draft.type == PROJECT_TYPE
                and any(
                    record.scope_id == scope.id and record.type == PROJECT_TYPE
                    for record in self._records.values()
                )
            ):
                raise InvalidRecord
            actor = actor_json(ctx)
            record = Record(
                draft.id,
                scope.owner,
                draft.scope_id,
                draft.type,
                version,
                title,
                body,
                draft.trust,
                draft.provenance or {},
                1,
                actor,
                actor,
                now,
                now,
            )
            self._events._append(unit, record_event(ctx, record, "record.created"))
            self._records[record.id] = record
            self._versions[record.id] = [
                RecordVersion(1, title, body, actor, now, record.trust, record.provenance)
            ]

            def undo() -> None:
                self._records.pop(record.id, None)
                self._versions.pop(record.id, None)

            unit.undo.append(undo)
            return record

    async def get(
        self, ctx: TenantContext, record_id: UUID, *, work: UnitOfWork | None = None
    ) -> Record | None:
        try:
            return self._visible(ctx, record_id)
        except RecordNotFound:
            return None

    async def query(self, ctx: TenantContext, query: RecordQuery) -> list[Record]:
        if not 1 <= query.limit <= 201:
            raise InvalidRecord
        if await self._scopes.get(ctx, query.scope_id) is None:
            raise RecordNotFound
        jsonpath_filter(query.where)  # Reject what PostgreSQL would reject.
        found = [
            record
            for record in self._records.values()
            if can_read(ctx, record.owner)
            and (
                record.scope_id == query.scope_id
                or (query.descendants and record.scope_id.startswith(query.scope_id + "/"))
            )
            and (not query.types or record.type in query.types)
            and matches(record.body, query.where)
            and (query.before is None or (record.updated_at, record.id) < query.before)
            and (query.text is None or _text_matches(record, query.text))
        ]
        found.sort(key=lambda record: (record.updated_at, record.id), reverse=True)
        return found[: query.limit]

    async def update(
        self,
        ctx: TenantContext,
        record_id: UUID,
        body: JsonObject,
        expected_version: int,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        trust: Trust | None = None,
        provenance: JsonObject | None = None,
    ) -> Record:
        async with self._work(ctx, work) as unit:
            current = self._writable(ctx, record_id)
            if current.version != expected_version:
                raise RecordConflict(current.version)
            schema_version, title, normalized = validate_body(current.type, body)
            actor = actor_json(ctx)
            record = replace(
                current,
                schema_version=schema_version,
                title=title,
                body=normalized,
                trust=current.trust
                if trust is None
                else derive(
                    (trust, content_trust(current.trust, current.provenance, reader=ctx.user_id))
                ),
                provenance=current.provenance if provenance is None else provenance,
                version=current.version + 1,
                updated_by=actor,
                updated_at=now,
            )
            self._events._append(unit, record_event(ctx, record, "record.updated"))
            self._records[record_id] = record
            versions = self._versions[record_id]
            versions.append(
                RecordVersion(
                    record.version, title, normalized, actor, now, record.trust, record.provenance
                )
            )

            def undo() -> None:
                self._records[record_id] = current
                versions.pop()

            unit.undo.append(undo)
            return record

    async def delete(
        self, ctx: TenantContext, record_id: UUID, *, work: UnitOfWork | None = None
    ) -> None:
        async with self._work(ctx, work) as unit:
            record = self._writable(ctx, record_id)
            if record.type == PROJECT_TYPE:
                raise RecordForbidden
            self._events._append(unit, record_event(ctx, record, "record.deleted"))
            versions = self._versions.pop(record_id)
            links = {key: at for key, at in self._links.items() if record_id in (key[0], key[2])}
            del self._records[record_id]
            for key in links:
                del self._links[key]

            def undo() -> None:
                self._records[record_id] = record
                self._versions[record_id] = versions
                self._links.update(links)

            unit.undo.append(undo)

    async def history(
        self, ctx: TenantContext, record_id: UUID, *, limit: int = 50
    ) -> list[RecordVersion]:
        if not 1 <= limit <= 200:
            raise InvalidRecord
        self._visible(ctx, record_id)
        return list(reversed(self._versions[record_id]))[:limit]

    async def link(
        self,
        ctx: TenantContext,
        src_id: UUID,
        rel: str,
        dst_id: UUID,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> RecordLink:
        if REL.fullmatch(rel) is None or src_id == dst_id:
            raise InvalidRecord
        async with self._work(ctx, work) as unit:
            source = self._writable(ctx, src_id)
            target = self._records.get(dst_id)
            if target is None or not can_read(ctx, target.owner) or target.owner != source.owner:
                raise RecordNotFound
            key = (src_id, rel, dst_id)
            if key in self._links:
                return RecordLink(src_id, rel, dst_id, self._links[key])
            self._events._append(
                unit, record_event(ctx, source, "record.linked", rel=rel, target_id=str(dst_id))
            )
            self._links[key] = now

            def undo() -> None:
                self._links.pop(key, None)

            unit.undo.append(undo)
            return RecordLink(src_id, rel, dst_id, now)

    async def unlink(
        self,
        ctx: TenantContext,
        src_id: UUID,
        rel: str,
        dst_id: UUID,
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        if REL.fullmatch(rel) is None:
            raise InvalidRecord
        async with self._work(ctx, work) as unit:
            source = self._writable(ctx, src_id)
            key = (src_id, rel, dst_id)
            if key not in self._links:
                raise RecordNotFound
            self._events._append(
                unit, record_event(ctx, source, "record.unlinked", rel=rel, target_id=str(dst_id))
            )
            created = self._links.pop(key)

            def undo() -> None:
                self._links[key] = created

            unit.undo.append(undo)

    async def links(self, ctx: TenantContext, record_id: UUID) -> list[RecordLink]:
        self._visible(ctx, record_id)
        found = [
            RecordLink(src, rel, dst, at)
            for (src, rel, dst), at in self._links.items()
            if record_id in (src, dst)
        ]
        return sorted(found, key=lambda link: (link.created_at, link.src_id, link.rel, link.dst_id))

    async def search(self, ctx: TenantContext, text: str, *, limit: int = 20) -> list[Record]:
        if not text.strip() or len(text) > 500 or not 1 <= limit <= 100:
            raise InvalidRecord
        found = [
            record
            for record in self._records.values()
            if can_read(ctx, record.owner) and _text_matches(record, text)
        ]
        found.sort(key=lambda record: (record.updated_at, record.id), reverse=True)
        return found[:limit]
