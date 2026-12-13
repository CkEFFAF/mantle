"""Atomic, private activity history. Public summaries never select inverse payloads."""

import base64
import json
import secrets
from collections.abc import Sequence
from contextvars import ContextVar
from datetime import datetime
from uuid import UUID

import asyncpg
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .actions_protocol import (
    Action,
    ActionMissing,
    ActionUnavailable,
    ActorKind,
    Apply,
    Cursor,
    validate,
)
from .database import Connection, Database
from .protocol import UnitOfWork
from .registry import tenant_query

_UNDO: ContextVar[Connection | None] = ContextVar("undo_connection", default=None)
_INSERT = """
    INSERT INTO public.action_log(owner_kind,owner_id,id,scope_id,target_owner_id,
        actor,action,target,before,after,undo,undoable,sensitive,run_id,created_at)
    VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14)
"""
_PAGE = """
    SELECT a.id,a.scope_id,a.target_owner_id,a.actor,a.action,a.target,a.before,a.after,
        (a.undoable AND (a.action NOT LIKE 'memory.%' OR l.id IS NOT NULL)) AS undoable,
        a.sensitive,a.run_id,a.created_at,COALESCE(a.undone_at,u.created_at) AS undone_at
    FROM public.action_log a
    LEFT JOIN public.memory_lineage l ON l.owner_id=a.target_owner_id
        AND l.owner_kind=(CASE WHEN a.target_owner_id=a.owner_id THEN 'user' ELSE 'group' END)::public.owner_kind
        AND l.id=(a.undo->>'lineage_id')::uuid
    LEFT JOIN public.memory_lineage u ON u.owner_id=l.owner_id AND u.owner_kind=l.owner_kind AND u.id=l.undone_by
    WHERE a.owner_id=$1 AND a.target_owner_id=ANY($2::uuid[])
        AND ($3::text IS NULL OR a.scope_id=$3 OR starts_with(a.scope_id,$3||'/'))
        AND ($4::text IS NULL OR a.actor->>'kind'=$4)
        AND ($5::timestamptz IS NULL OR (a.created_at,a.id)<($5,$6::uuid))
    ORDER BY a.created_at DESC,a.id DESC LIMIT $7
"""
_LOCK = """
    SELECT * FROM public.action_log WHERE owner_id=$1 AND id=$2
        AND target_owner_id=ANY($3::uuid[]) FOR NO KEY UPDATE
"""
_MARK = "UPDATE public.action_log SET undone_at=$3 WHERE owner_id=$1 AND id=$2"


def _summary(row: asyncpg.Record) -> Action:
    return Action(
        id=row["id"],
        scope_id=row["scope_id"],
        target_owner_id=row["target_owner_id"],
        actor=row["actor"]["kind"],
        actor_id=row["actor"]["id"],
        action=row["action"],
        target_id=row["target"]["id"],
        before_version=row["before"]["version"],
        after_version=row["after"]["version"],
        undoable=row["undoable"],
        sensitive=row["sensitive"],
        run_id=row["run_id"],
        created_at=row["created_at"],
        undone_at=row["undone_at"],
    )


def _aad(ctx: TenantContext, row: Action) -> bytes:
    return b"mantle:bot-settings:v1:" + ctx.user_id.bytes + row.id.bytes + row.target_id.bytes


def _seal(db: Database, ctx: TenantContext, row: Action, inverse: JsonObject) -> JsonObject | None:
    # Reserve space for the key id, nonce, tag and base64 within the 512 KiB envelope.
    raw = json.dumps(inverse, ensure_ascii=False, separators=(",", ":")).encode("utf8")
    if len(raw) > 384 * 1024 - 256:
        # Older deployments admitted unbounded settings. Never truncate an inverse.
        return None
    ring = db.action_keys
    if ring is None:
        raise ActionUnavailable
    kid = ring.active_id
    nonce = secrets.token_bytes(12)
    cipher = AESGCM(ring.keys_by_id()[kid].get_secret_value())
    payload = cipher.encrypt(nonce, raw, _aad(ctx, row))
    return {"kid": kid, "sealed": base64.b64encode(nonce + payload).decode("ascii")}


def _open(db: Database, ctx: TenantContext, row: Action, inverse: JsonObject) -> JsonObject:
    if db.action_keys is None:
        raise ActionUnavailable
    try:
        key = db.action_keys.keys_by_id()[str(inverse["kid"])]
        data = base64.b64decode(str(inverse["sealed"]), validate=True)
        raw = AESGCM(key.get_secret_value()).decrypt(data[:12], data[12:], _aad(ctx, row))
        result: JsonObject = json.loads(raw)
        return result
    except (KeyError, InvalidTag, ValueError):
        raise ActionUnavailable from None


def _values(
    db: Database, ctx: TenantContext, row: Action, inverse: JsonObject | None
) -> tuple[object, ...]:
    validate(ctx, row, inverse)
    if inverse is not None and row.action == "bot.settings":
        inverse = _seal(db, ctx, row, inverse)
        if inverse is None:
            row = row.model_copy(update={"undoable": False})
    return (
        ctx.user_id,
        row.id,
        row.scope_id,
        row.target_owner_id,
        {"kind": row.actor, "id": str(row.actor_id) if row.actor_id else None},
        row.action,
        {"id": str(row.target_id)},
        {"version": row.before_version},
        {"version": row.after_version},
        inverse,
        row.undoable,
        row.sensitive,
        row.run_id,
        row.created_at,
    )


async def _insert(
    db: Database, conn: Connection, ctx: TenantContext, row: Action, inverse: JsonObject | None
) -> None:
    try:
        await conn.execute(_INSERT, *_values(db, ctx, row, inverse))
    except asyncpg.UniqueViolationError:
        raise ActionUnavailable from None


async def acknowledge_memory_undo(
    conn: Connection, ctx: TenantContext, lines: list[UUID], at: datetime
) -> None:
    # M3 locks lineage first. Never wait for a concurrent M4 reversal holding
    # the action lock in the opposite order. The feed also verifies the lineage.
    if lines and _UNDO.get() is not conn:
        await conn.execute(
            """
            UPDATE public.action_log SET undone_at=$3 WHERE owner_id=$1 AND id IN (
               SELECT id FROM public.action_log WHERE owner_id=$1 AND action LIKE 'memory.%'
                 AND undone_at IS NULL AND undo->>'lineage_id'=ANY($2::text[])
               FOR NO KEY UPDATE SKIP LOCKED)
        """,
            ctx.user_id,
            [str(key) for key in lines],
            at,
        )


async def record_maintenance(
    db: Database,
    conn: Connection,
    ctx: TenantContext,
    changes: Sequence[tuple[UUID, str, str, int, UUID]],
    now: datetime,
) -> None:
    """Keep the maintenance worker's bounded page as a single batch."""
    ids = db.action_ids
    if ids is None:
        return
    values = []
    for target, scope, operation, version, lineage in changes:
        action = Action(
            id=ids(),
            action=f"memory.{operation}",
            target_id=target,
            scope_id=scope,
            target_owner_id=ctx.user_id,
            actor="writer",
            before_version=version - 1,
            after_version=version,
            undoable=True,
            created_at=now,
        )
        values.append(_values(db, ctx, action, {"lineage_id": str(lineage)}))
    await conn.executemany(_INSERT, values)


def bot_origin(provenance: JsonObject | None) -> tuple[UUID | None, UUID | None]:
    if provenance and provenance.get("kind") == "bot":
        try:
            bot = UUID(str(provenance.get("bot_id")))
            ref = str(provenance.get("ref"))
            return bot, UUID(ref[4:]) if ref.startswith("run:") else None
        except ValueError:
            pass
    return None, None


async def record_action(
    db: Database,
    conn: Connection,
    ctx: TenantContext,
    action: str,
    target: UUID,
    scope: str,
    now: datetime,
    *,
    owner: UUID | None = None,
    before: int,
    after: int,
    inverse: JsonObject | None,
    actor: ActorKind = "user",
    bot_id: UUID | None = None,
    sensitive: bool = False,
    run_id: UUID | None = None,
) -> None:
    """Called on the mutation's connection. Undo emits normal events but no recursive action."""
    if db.action_ids is None or _UNDO.get() is conn:
        return
    row = Action(
        id=db.action_ids(),
        action=action,
        target_id=target,
        scope_id=scope,
        target_owner_id=owner or ctx.user_id,
        created_at=now,
        actor=actor,
        actor_id=ctx.user_id if actor == "user" else bot_id,
        run_id=run_id,
        before_version=before,
        after_version=after,
        undoable=inverse is not None,
        sensitive=sensitive,
    )
    await _insert(db, conn, ctx, row, inverse)


class PostgresActionStore:
    def __init__(self, database: Database) -> None:
        self.db = database

    @tenant_query
    async def add(
        self,
        ctx: TenantContext,
        action: Action,
        inverse: JsonObject | None,
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        async with self.db.unit_of_work(ctx, work) as unit:
            await _insert(self.db, unit.connection_for(self.db, ctx), ctx, action, inverse)

    @tenant_query
    async def page(
        self,
        ctx: TenantContext,
        *,
        scope: str | None,
        actor: ActorKind | None,
        before: Cursor | None,
        limit: int,
    ) -> list[Action]:
        async with self.db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                _PAGE,
                ctx.user_id,
                [ctx.user_id, *ctx.group_ids],
                scope,
                actor,
                *(before or (None, None)),
                limit,
            )
            return [_summary(row) for row in rows]

    @tenant_query
    async def undo(
        self,
        ctx: TenantContext,
        key: UUID,
        at: datetime,
        apply: Apply,
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        async with self.db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self.db, ctx)
            row = await conn.fetchrow(_LOCK, ctx.user_id, key, [ctx.user_id, *ctx.group_write_ids])
            if row is None:
                raise ActionMissing
            entry = _summary(row)
            if entry.undone_at is not None or not entry.undoable:
                raise ActionUnavailable
            inverse: JsonObject = row["undo"]
            if entry.action == "bot.settings":
                inverse = _open(self.db, ctx, entry, inverse)
            token = _UNDO.set(conn)
            try:
                await apply(entry, inverse, unit)
                await conn.execute(_MARK, ctx.user_id, key, at)
            finally:
                _UNDO.reset(token)


async def device_action(
    db: Database,
    ctx: TenantContext,
    device: UUID,
    op: str,
    run: UUID,
    now: datetime,
    *,
    bot: UUID | None = None,
    scope: str | None = None,
    work: UnitOfWork | None = None,
) -> None:
    """No remote I/O under a transaction. Never persist command, path or output."""
    if db.action_ids is None:
        return
    row = Action(
        id=db.action_ids(),
        scope_id=scope or f"user:{ctx.user_id}",
        target_owner_id=ctx.user_id,
        action="device.command" if op == "shell.exec" else "device.write",
        target_id=device,
        actor="bot" if bot else "user",
        actor_id=bot or ctx.user_id,
        run_id=run,
        before_version=0,
        after_version=0,
        undoable=False,
        created_at=now,
    )
    await PostgresActionStore(db).add(ctx, row, None, work=work)
