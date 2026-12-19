"""In-memory collection store with the same behaviour as ``PostgresCollectionStore``.

Private values are kept apart from ``values`` exactly as the PostgreSQL store keeps them sealed,
so the same contract tests prove that nothing private leaks into listings or bot reads.
"""

import json
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from pydantic import JsonValue

from mantle.core.tenancy import TenantContext

from .collections_protocol import (
    MAX_ROWS,
    MAX_SECRET_BYTES,
    MAX_VALUES_BYTES,
    Collection,
    CollectionConflict,
    CollectionNotFound,
    Field,
    InvalidCollection,
    Row,
    RowVersion,
    check_collection,
    check_fields,
    split,
)

type _Key = tuple[UUID, UUID]


def _size(value: object) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


class InMemoryCollectionStore:
    def __init__(self) -> None:
        self._collections: dict[_Key, Collection] = {}
        self._rows: dict[_Key, Row] = {}
        self._secrets: dict[_Key, dict[str, JsonValue]] = {}
        self._versions: dict[_Key, list[RowVersion]] = {}
        self.revealed: list[tuple[UUID, UUID, tuple[str, ...]]] = []

    def _count(self, owner: UUID, collection_id: UUID) -> int:
        return sum(
            1
            for (o, _), row in self._rows.items()
            if o == owner and row.collection_id == collection_id
        )

    def _live(self, ctx: TenantContext, collection_id: UUID) -> Collection:
        found = self._collections.get((ctx.user_id, collection_id))
        if found is None:
            raise CollectionNotFound
        return replace(found, row_count=self._count(ctx.user_id, collection_id))

    async def collections(self, ctx: TenantContext, *, archived: bool = False) -> list[Collection]:
        found = [
            self._live(ctx, c.id)
            for (owner, _), c in self._collections.items()
            if owner == ctx.user_id and (archived or not c.archived)
        ]
        found.sort(key=lambda c: (c.created_at.timestamp() if c.created_at else 0.0, str(c.id)))
        return found

    async def get_collection(self, ctx: TenantContext, collection_id: UUID) -> Collection:
        return self._live(ctx, collection_id)

    async def create_collection(
        self, ctx: TenantContext, collection: Collection, now: datetime
    ) -> Collection:
        check_collection(collection)
        if any(
            owner == ctx.user_id and (c.key == collection.key or c.id == collection.id)
            for (owner, _), c in self._collections.items()
        ):
            raise CollectionConflict(1)
        stored = replace(collection, version=1, created_at=now, archived=False, row_count=0)
        self._collections[(ctx.user_id, collection.id)] = stored
        return stored

    async def update_collection(
        self, ctx: TenantContext, collection: Collection, now: datetime, *, expected: int
    ) -> Collection:
        current = self._live(ctx, collection.id)
        check_collection(replace(collection, key=current.key, fields=current.fields))
        if current.version != expected:
            raise CollectionConflict(current.version)
        stored = replace(
            current,
            name=collection.name.strip(),
            icon=collection.icon,
            description=collection.description,
            readers=collection.readers,
            archived=collection.archived,
            version=expected + 1,
        )
        self._collections[(ctx.user_id, collection.id)] = stored
        return self._live(ctx, collection.id)

    async def set_fields(
        self,
        ctx: TenantContext,
        collection_id: UUID,
        fields: tuple[Field, ...],
        now: datetime,
        *,
        expected: int,
    ) -> Collection:
        check_fields(fields)
        current = self._live(ctx, collection_id)
        if current.version != expected:
            raise CollectionConflict(current.version)
        for key, row in list(self._rows.items()):
            if key[0] != ctx.user_id or row.collection_id != collection_id:
                continue
            public, private = split(fields, row.values, self._secrets.get(key, {}))
            if _size(public) > MAX_VALUES_BYTES:
                raise InvalidCollection("values")
            self._secrets[key] = private
            self._rows[key] = replace(row, values=public, secret_keys=tuple(sorted(private)))
        self._collections[(ctx.user_id, collection_id)] = replace(
            current, fields=fields, version=expected + 1
        )
        return self._live(ctx, collection_id)

    async def rows(
        self,
        ctx: TenantContext,
        collection_id: UUID,
        *,
        text: str | None = None,
        limit: int = 200,
    ) -> list[Row]:
        self._live(ctx, collection_id)
        needle = (text or "").strip().casefold()
        found = [
            row
            for (owner, _), row in self._rows.items()
            if owner == ctx.user_id
            and row.collection_id == collection_id
            and (not needle or needle in json.dumps(row.values, ensure_ascii=False).casefold())
        ]
        found.sort(
            key=lambda r: (r.updated_at.timestamp() if r.updated_at else 0.0, str(r.id)),
            reverse=True,
        )
        return found[: max(1, min(limit, 500))]

    async def get_row(self, ctx: TenantContext, row_id: UUID) -> Row:
        found = self._rows.get((ctx.user_id, row_id))
        if found is None:
            raise CollectionNotFound
        return found

    async def save_row(
        self,
        ctx: TenantContext,
        row: Row,
        secrets: dict[str, JsonValue | None],
        now: datetime,
        *,
        expected: int | None = None,
        actor: str = "user",
    ) -> Row:
        key = (ctx.user_id, row.id)
        collection = self._live(ctx, row.collection_id)
        if _size(row.values) > MAX_VALUES_BYTES:
            raise InvalidCollection("values")
        current = self._rows.get(key)
        if expected is None:
            if current is not None:
                raise CollectionConflict(1)
            if collection.row_count >= MAX_ROWS:
                raise InvalidCollection("rows")
            private: dict[str, JsonValue] = {}
        else:
            if current is None or current.collection_id != row.collection_id:
                raise CollectionNotFound
            if current.version != expected:
                raise CollectionConflict(current.version)
            private = dict(self._secrets.get(key, {}))
        for name, value in secrets.items():
            if value is None:
                private.pop(name, None)
            else:
                private[name] = value
        if _size(private) > MAX_SECRET_BYTES:
            raise InvalidCollection("secrets")
        version = 1 if expected is None else expected + 1
        stored = replace(
            row,
            secret_keys=tuple(sorted(private)),
            version=version,
            created_at=now if current is None else current.created_at,
            updated_at=now,
        )
        self._rows[key] = stored
        self._secrets[key] = private
        self._versions.setdefault(key, []).append(
            RowVersion(version, dict(row.values), stored.secret_keys, actor, now)
        )
        return stored

    async def delete_row(self, ctx: TenantContext, row_id: UUID) -> None:
        key = (ctx.user_id, row_id)
        if self._rows.pop(key, None) is None:
            raise CollectionNotFound
        self._secrets.pop(key, None)
        self._versions.pop(key, None)

    async def reveal(
        self, ctx: TenantContext, row_id: UUID, request_id: UUID | None = None
    ) -> dict[str, JsonValue]:
        row = await self.get_row(ctx, row_id)
        opened = dict(self._secrets.get((ctx.user_id, row_id), {}))
        self.revealed.append((ctx.user_id, row.id, tuple(sorted(opened))))
        return opened

    async def history(self, ctx: TenantContext, row_id: UUID) -> list[RowVersion]:
        await self.get_row(ctx, row_id)
        return list(reversed(self._versions.get((ctx.user_id, row_id), [])))

    async def rows_for_bots(
        self, ctx: TenantContext, collection_id: UUID, *, text: str | None = None, limit: int = 50
    ) -> list[Row]:
        return [
            replace(row, secret_keys=())
            for row in await self.rows(ctx, collection_id, text=text, limit=limit)
            if row.confirmed
        ]
