"""PostgreSQL collection store (0055). Every statement is fixed; values are parameters.

Private field values are sealed with the instance data key (AES-GCM, ``sealed_json``) bound to
the owner and row id; ``data`` never holds a private key. ``rows_for_bots`` does not select the
sealed column at all.
"""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg
from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext

from . import sealed_json
from .collections_protocol import (
    MAX_ROWS,
    MAX_SECRET_BYTES,
    MAX_VALUES_BYTES,
    Collection,
    CollectionConflict,
    CollectionNotFound,
    Field,
    InvalidCollection,
    Readers,
    Row,
    RowSource,
    RowVersion,
    SecretsUnavailable,
    check_collection,
    check_fields,
    split,
)
from .database import Connection, Database
from .events import PostgresEventLog
from .events_protocol import EventActor, EventDraft
from .protocol import Owner
from .registry import tenant_query

_COLLECTION = (
    "c.id,c.key,c.name,c.icon,c.description,c.template_key,c.readers,c.archived,c.version,"
    "c.created_at,(SELECT count(*) FROM public.daily_rows r"
    " WHERE r.owner_id=c.owner_id AND r.collection_id=c.id) AS row_count"
)
_COLLECTIONS = (
    "SELECT " + _COLLECTION + " FROM public.daily_collections c WHERE c.owner_id=$1"
    " AND ($2 OR NOT c.archived) ORDER BY c.created_at, c.id LIMIT 200"
)
_COLLECTION_GET = (
    "SELECT " + _COLLECTION + " FROM public.daily_collections c WHERE c.owner_id=$1 AND c.id=$2"
)
_FIELDS = (
    "SELECT collection_id,key,label,type,options,private,expiry,required FROM public.daily_fields"
    " WHERE owner_id=$1 AND collection_id=ANY($2::uuid[]) ORDER BY collection_id, idx"
)
_COLLECTION_NEW = (
    "INSERT INTO public.daily_collections(owner_kind,owner_id,id,key,name,icon,description,"
    "template_key,readers,created_at,updated_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$9)"
)
_FIELD_NEW = (
    "INSERT INTO public.daily_fields(owner_kind,owner_id,collection_id,key,label,type,options,"
    "private,expiry,required,idx) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10)"
)
_FIELDS_DEL = "DELETE FROM public.daily_fields WHERE owner_id=$1 AND collection_id=$2"
_COLLECTION_SET = (
    "UPDATE public.daily_collections SET name=$3,icon=$4,description=$5,readers=$6,archived=$7,"
    "updated_at=$8,version=version+1 WHERE owner_id=$1 AND id=$2 AND version=$9 RETURNING id"
)
_COLLECTION_BUMP = (
    "UPDATE public.daily_collections SET updated_at=$3,version=version+1"
    " WHERE owner_id=$1 AND id=$2 AND version=$4 RETURNING id"
)
_COLLECTION_VERSION = "SELECT version FROM public.daily_collections WHERE owner_id=$1 AND id=$2"
_ROW_COUNT = "SELECT count(*) FROM public.daily_rows WHERE owner_id=$1 AND collection_id=$2"

_ROW = "id,collection_id,data,secret_keys,source,confirmed,version,created_at,updated_at"
_ROWS = (
    "SELECT " + _ROW + " FROM public.daily_rows WHERE owner_id=$1 AND collection_id=$2"
    " AND ($3::text IS NULL OR data::text ILIKE '%' || $3 || '%' ESCAPE '\\')"
    " ORDER BY updated_at DESC, id DESC LIMIT $4"
)
_BOT_ROW = "id,collection_id,data,source,confirmed,version,created_at,updated_at"
_BOT_ROWS = (
    "SELECT " + _BOT_ROW + " FROM public.daily_rows WHERE owner_id=$1 AND collection_id=$2"
    " AND confirmed AND ($3::text IS NULL OR data::text ILIKE '%' || $3 || '%' ESCAPE '\\')"
    " ORDER BY updated_at DESC, id DESC LIMIT $4"
)
_ROW_GET = "SELECT " + _ROW + " FROM public.daily_rows WHERE owner_id=$1 AND id=$2"
_ROW_SEALED = (
    "SELECT collection_id,secret,secret_keys,version FROM public.daily_rows"
    " WHERE owner_id=$1 AND id=$2 FOR UPDATE"
)
_ROWS_SEALED = (
    "SELECT id,data,secret FROM public.daily_rows WHERE owner_id=$1 AND collection_id=$2 FOR UPDATE"
)
_ROW_NEW = (
    "INSERT INTO public.daily_rows(owner_kind,owner_id,id,collection_id,data,secret,secret_keys,"
    "source,confirmed,created_at,updated_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$9)"
    " RETURNING " + _ROW
)
_ROW_SET = (
    "UPDATE public.daily_rows SET data=$3,secret=$4,secret_keys=$5,source=$6,confirmed=$7,"
    "updated_at=$8,version=version+1 WHERE owner_id=$1 AND id=$2 RETURNING " + _ROW
)
_ROW_REFILE = (
    "UPDATE public.daily_rows SET data=$3,secret=$4,secret_keys=$5,updated_at=$6"
    " WHERE owner_id=$1 AND id=$2"
)
_ROW_DEL = "DELETE FROM public.daily_rows WHERE owner_id=$1 AND id=$2 RETURNING id"
_VERSION_NEW = (
    "INSERT INTO public.daily_row_versions(owner_kind,owner_id,row_id,version,data,secret,"
    "secret_keys,actor,created_at) VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8)"
)
_VERSIONS = (
    "SELECT version,data,secret_keys,actor,created_at FROM public.daily_row_versions"
    " WHERE owner_id=$1 AND row_id=$2 ORDER BY version DESC LIMIT 50"
)


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _aad(owner: UUID, row_id: UUID) -> bytes:
    return f"daily_row:{owner}:{row_id}".encode()


def _like(text: str | None) -> str | None:
    if text is None or not text.strip():
        return None
    return text.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")[:100]


def _size(value: object) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def _field(row: asyncpg.Record) -> Field:
    return Field(
        row["key"],
        row["label"],
        row["type"],
        _json(row["options"]) or {},
        row["private"],
        row["expiry"],
        row["required"],
    )


def _readers(value: Any) -> Readers:
    data = _json(value) or {}
    return Readers(data.get("mode", "none"), tuple(UUID(b) for b in data.get("bot_ids", ())))


def _readers_json(readers: Readers) -> dict[str, Any]:
    data: dict[str, Any] = {"mode": readers.mode}
    if readers.mode == "bots":
        data["bot_ids"] = [str(b) for b in readers.bot_ids]
    return data


def _collection(row: asyncpg.Record, fields: tuple[Field, ...]) -> Collection:
    return Collection(
        row["id"],
        row["key"],
        row["name"],
        row["icon"],
        row["description"],
        row["template_key"],
        _readers(row["readers"]),
        fields,
        row["archived"],
        row["version"],
        int(row["row_count"]),
        row["created_at"],
    )


def _source(value: Any) -> RowSource:
    data = _json(value) or {}
    return RowSource(data.get("kind", "user"), data.get("ref"), data.get("label"))


def _source_json(source: RowSource) -> dict[str, Any]:
    data: dict[str, Any] = {"kind": source.kind}
    if source.ref:
        data["ref"] = source.ref[:200]
    if source.label:
        data["label"] = source.label[:80]
    return data


def _row(row: asyncpg.Record) -> Row:
    return Row(
        row["id"],
        row["collection_id"],
        _json(row["data"]),
        tuple(row.get("secret_keys") or ()),
        _source(row["source"]),
        row["confirmed"],
        row["version"],
        row["created_at"],
        row["updated_at"],
    )


class PostgresCollectionStore:
    def __init__(self, database: Database, events: PostgresEventLog, keys: KeyRing | None) -> None:
        self._db, self._events, self._keys = database, events, keys

    def _seal(self, owner: UUID, row_id: UUID, private: dict[str, JsonValue]) -> JsonObject | None:
        if not private:
            return None
        try:
            envelope = sealed_json.seal(
                self._keys, dict(private), _aad(owner, row_id), MAX_SECRET_BYTES
            )
        except sealed_json.Unavailable:
            raise SecretsUnavailable from None
        if envelope is None:
            raise InvalidCollection("secrets")
        return envelope

    def _open(self, owner: UUID, row_id: UUID, envelope: Any) -> dict[str, JsonValue]:
        if envelope is None:
            return {}
        try:
            return dict(sealed_json.unseal(self._keys, _json(envelope), _aad(owner, row_id)))
        except sealed_json.Unavailable:
            raise SecretsUnavailable from None

    async def _with_fields(
        self, conn: Connection, owner: UUID, rows: list[asyncpg.Record]
    ) -> list[Collection]:
        if not rows:
            return []
        by: dict[UUID, list[Field]] = {}
        for item in await conn.fetch(_FIELDS, owner, [r["id"] for r in rows]):
            by.setdefault(item["collection_id"], []).append(_field(item))
        return [_collection(r, tuple(by.get(r["id"], ()))) for r in rows]

    async def _get(self, conn: Connection, owner: UUID, collection_id: UUID) -> Collection:
        row = await conn.fetchrow(_COLLECTION_GET, owner, collection_id)
        if row is None:
            raise CollectionNotFound
        return (await self._with_fields(conn, owner, [row]))[0]

    @tenant_query
    async def collections(self, ctx: TenantContext, *, archived: bool = False) -> list[Collection]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_COLLECTIONS, ctx.user_id, archived)
            return await self._with_fields(conn, ctx.user_id, list(rows))

    @tenant_query
    async def get_collection(self, ctx: TenantContext, collection_id: UUID) -> Collection:
        async with self._db.tenant_transaction(ctx) as conn:
            return await self._get(conn, ctx.user_id, collection_id)

    @tenant_query
    async def create_collection(
        self, ctx: TenantContext, collection: Collection, now: datetime
    ) -> Collection:
        check_collection(collection)
        async with self._db.tenant_transaction(ctx) as conn:
            try:
                await conn.execute(
                    _COLLECTION_NEW,
                    ctx.user_id,
                    collection.id,
                    collection.key,
                    collection.name.strip(),
                    collection.icon,
                    collection.description,
                    collection.template_key,
                    _readers_json(collection.readers),
                    now,
                )
            except asyncpg.UniqueViolationError:
                raise CollectionConflict(1) from None
            await self._insert_fields(conn, ctx.user_id, collection.id, collection.fields)
            return await self._get(conn, ctx.user_id, collection.id)

    async def _insert_fields(
        self, conn: Connection, owner: UUID, collection_id: UUID, fields: tuple[Field, ...]
    ) -> None:
        await conn.executemany(
            _FIELD_NEW,
            [
                (
                    owner,
                    collection_id,
                    f.key,
                    f.label.strip(),
                    f.type,
                    f.options,
                    f.private,
                    f.expiry,
                    f.required,
                    idx,
                )
                for idx, f in enumerate(fields)
            ],
        )

    async def _bump(
        self, conn: Connection, owner: UUID, collection_id: UUID, now: datetime, expected: int
    ) -> None:
        if await conn.fetchval(_COLLECTION_BUMP, owner, collection_id, now, expected) is None:
            current = await conn.fetchval(_COLLECTION_VERSION, owner, collection_id)
            if current is None:
                raise CollectionNotFound
            raise CollectionConflict(current)

    @tenant_query
    async def update_collection(
        self, ctx: TenantContext, collection: Collection, now: datetime, *, expected: int
    ) -> Collection:
        async with self._db.tenant_transaction(ctx) as conn:
            current = await self._get(conn, ctx.user_id, collection.id)
            check_collection(replace_meta(current, collection))
            changed = await conn.fetchval(
                _COLLECTION_SET,
                ctx.user_id,
                collection.id,
                collection.name.strip(),
                collection.icon,
                collection.description,
                _readers_json(collection.readers),
                collection.archived,
                now,
                expected,
            )
            if changed is None:
                raise CollectionConflict(current.version)
            return await self._get(conn, ctx.user_id, collection.id)

    @tenant_query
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
        async with self._db.tenant_transaction(ctx) as conn:
            await self._bump(conn, ctx.user_id, collection_id, now, expected)
            await conn.execute(_FIELDS_DEL, ctx.user_id, collection_id)
            await self._insert_fields(conn, ctx.user_id, collection_id, fields)
            for row in await conn.fetch(_ROWS_SEALED, ctx.user_id, collection_id):
                plain = _json(row["data"])
                public, private = split(
                    fields, plain, self._open(ctx.user_id, row["id"], row["secret"])
                )
                if _size(public) > MAX_VALUES_BYTES:
                    raise InvalidCollection("values")
                await conn.execute(
                    _ROW_REFILE,
                    ctx.user_id,
                    row["id"],
                    public,
                    self._seal(ctx.user_id, row["id"], private),
                    sorted(private),
                    now,
                )
            return await self._get(conn, ctx.user_id, collection_id)

    @tenant_query
    async def rows(
        self,
        ctx: TenantContext,
        collection_id: UUID,
        *,
        text: str | None = None,
        limit: int = 200,
    ) -> list[Row]:
        async with self._db.tenant_transaction(ctx) as conn:
            await self._get(conn, ctx.user_id, collection_id)
            found = await conn.fetch(
                _ROWS, ctx.user_id, collection_id, _like(text), max(1, min(limit, 500))
            )
        return [_row(r) for r in found]

    @tenant_query
    async def get_row(self, ctx: TenantContext, row_id: UUID) -> Row:
        async with self._db.tenant_transaction(ctx) as conn:
            found = await conn.fetchrow(_ROW_GET, ctx.user_id, row_id)
        if found is None:
            raise CollectionNotFound
        return _row(found)

    @tenant_query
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
        if _size(row.values) > MAX_VALUES_BYTES:
            raise InvalidCollection("values")
        async with self._db.tenant_transaction(ctx) as conn:
            await self._get(conn, ctx.user_id, row.collection_id)
            if expected is None:
                if await conn.fetchval(_ROW_COUNT, ctx.user_id, row.collection_id) >= MAX_ROWS:
                    raise InvalidCollection("rows")
                private: dict[str, JsonValue] = {}
            else:
                current = await conn.fetchrow(_ROW_SEALED, ctx.user_id, row.id)
                if current is None or current["collection_id"] != row.collection_id:
                    raise CollectionNotFound
                if current["version"] != expected:
                    raise CollectionConflict(current["version"])
                private = self._open(ctx.user_id, row.id, current["secret"])
            for name, value in secrets.items():
                if value is None:
                    private.pop(name, None)
                else:
                    private[name] = value
            sealed = self._seal(ctx.user_id, row.id, private)
            keys = sorted(private)
            if expected is None:
                try:
                    saved = await conn.fetchrow(
                        _ROW_NEW,
                        ctx.user_id,
                        row.id,
                        row.collection_id,
                        row.values,
                        sealed,
                        keys,
                        _source_json(row.source),
                        row.confirmed,
                        now,
                    )
                except asyncpg.UniqueViolationError:
                    raise CollectionConflict(1) from None
            else:
                saved = await conn.fetchrow(
                    _ROW_SET,
                    ctx.user_id,
                    row.id,
                    row.values,
                    sealed,
                    keys,
                    _source_json(row.source),
                    row.confirmed,
                    now,
                )
            assert saved is not None
            await conn.execute(
                _VERSION_NEW,
                ctx.user_id,
                row.id,
                saved["version"],
                row.values,
                sealed,
                keys,
                actor[:60],
                now,
            )
        return _row(saved)

    @tenant_query
    async def delete_row(self, ctx: TenantContext, row_id: UUID) -> None:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchval(_ROW_DEL, ctx.user_id, row_id) is None:
                raise CollectionNotFound

    @tenant_query
    async def reveal(
        self, ctx: TenantContext, row_id: UUID, request_id: UUID | None = None
    ) -> dict[str, JsonValue]:
        async with self._db.unit_of_work(ctx) as unit:
            conn = unit.connection_for(self._db, ctx)
            current = await conn.fetchrow(_ROW_SEALED, ctx.user_id, row_id)
            if current is None:
                raise CollectionNotFound
            opened = self._open(ctx.user_id, row_id, current["secret"])
            await self._events.append(
                ctx,
                EventDraft(
                    Owner.user(ctx.user_id),
                    EventActor("user", ctx.user_id, "session"),
                    "daily.secret.revealed",
                    {
                        "row_id": str(row_id),
                        "collection_id": str(current["collection_id"]),
                        "fields": list[JsonValue](sorted(opened)),
                    },
                    scope_id=f"user:{ctx.user_id}",
                    request_id=request_id,
                ),
                uow=unit,
            )
        return opened

    @tenant_query
    async def history(self, ctx: TenantContext, row_id: UUID) -> list[RowVersion]:
        async with self._db.tenant_transaction(ctx) as conn:
            if await conn.fetchrow(_ROW_GET, ctx.user_id, row_id) is None:
                raise CollectionNotFound
            found = await conn.fetch(_VERSIONS, ctx.user_id, row_id)
        return [
            RowVersion(
                r["version"], _json(r["data"]), tuple(r["secret_keys"]), r["actor"], r["created_at"]
            )
            for r in found
        ]

    @tenant_query
    async def rows_for_bots(
        self, ctx: TenantContext, collection_id: UUID, *, text: str | None = None, limit: int = 50
    ) -> list[Row]:
        async with self._db.tenant_transaction(ctx) as conn:
            await self._get(conn, ctx.user_id, collection_id)
            found = await conn.fetch(
                _BOT_ROWS, ctx.user_id, collection_id, _like(text), max(1, min(limit, 200))
            )
        return [_row(r) for r in found]


def replace_meta(current: Collection, wanted: Collection) -> Collection:
    """The collection after a metadata update: key and fields never change this way."""
    return Collection(
        current.id,
        current.key,
        wanted.name,
        wanted.icon,
        wanted.description,
        current.template_key,
        wanted.readers,
        current.fields,
        wanted.archived,
    )
