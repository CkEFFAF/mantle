"""Tenant repositories for saved work and its private, immutable copies."""

from uuid import UUID

from mantle.core.tenancy import TenantContext

from .continuity_protocol import Draft, Handoff, Instance, Missing, Packet, Stale, Template
from .database import Connection, Database
from .layouts import _check_scope, _check_targets
from .layouts_protocol import LayoutUnavailable, validate_layout
from .protocol import UnitOfWork
from .registry import tenant_query

_GLOBAL = UUID(int=0)
_LIST = """
    SELECT id,kind,name,version,body,source FROM public.templates
    WHERE owner_id IN ($1,$2) AND ($3::uuid IS NULL OR id>$3)
    ORDER BY id LIMIT $4
"""
_GET = """
    SELECT id,kind,name,version,body,source FROM public.templates
    WHERE owner_id IN ($1,$2) AND id=$3
"""
_LOCK = """
    SELECT version,kind FROM public.templates WHERE owner_id=$1 AND id=$2 AND source='user'
    FOR UPDATE
"""
_INSERT = """
    INSERT INTO public.templates(owner_kind,owner_id,id,name,body,kind,source,version)
    VALUES ('user',$1,$2,$3,$4,$5,'user',1)
    RETURNING id,kind,name,version,body,source
"""
_UPDATE = """
    UPDATE public.templates SET name=$3,body=$4,version=version+1
    WHERE owner_id=$1 AND id=$2 AND source='user' AND kind=$5
    RETURNING id,kind,name,version,body,source
"""
_DELETE = "DELETE FROM public.templates WHERE owner_id=$1 AND id=$2 AND source='user'"
_COPY = """
    INSERT INTO public.template_instances(owner_kind,owner_id,id,template_id,version,name,kind,body,created_at)
    SELECT 'user',$1,$2,id,version,$3,kind,body,$4 FROM public.templates
    WHERE owner_id IN ($1,$5) AND id=$6 AND version=$7 AND kind=$8 AND body=$9
    RETURNING id
"""
_COPIES = """
    SELECT i.id,i.template_id,i.kind,i.name,i.body,i.version,i.created_at,t.version AS latest
    FROM public.template_instances i LEFT JOIN public.templates t
      ON t.owner_id IN ($1,$2) AND t.id=i.template_id
    WHERE i.owner_id=$1 AND ($3::uuid IS NULL OR i.id<$3)
    ORDER BY i.id DESC LIMIT $4
"""
_FORGET = "DELETE FROM public.template_instances WHERE owner_id=$1 AND id=$2 RETURNING id"
_TRANSFER = """
    INSERT INTO public.device_handoffs(owner_kind,owner_id,id,device_id,packet,created_at)
    VALUES ('user',$1,$2,$3,$4,$5)
"""
_HANDOFF = "SELECT id,packet,created_at FROM public.device_handoffs WHERE owner_id=$1 AND id=$2"
_WITHDRAW = "DELETE FROM public.device_handoffs WHERE owner_id=$1 AND id=$2 RETURNING id"
_DEVICE = (
    "SELECT id FROM public.devices WHERE owner_id=$1 AND id=$2 AND revoked_at IS NULL FOR SHARE"
)
_TARGETS = {
    "conversation": "SELECT id FROM public.conversations WHERE owner_id=$1 AND id=ANY($2::uuid[]) AND archived_at IS NULL FOR SHARE",
    "file": "SELECT id FROM public.library_items WHERE owner_id=$1 AND id=ANY($2::uuid[]) AND kind='file' AND deleted_at IS NULL FOR SHARE",
    "task": "SELECT id FROM public.tasks WHERE owner_id=$1 AND id=ANY($2::uuid[]) FOR SHARE",
    "record": "SELECT id FROM public.records WHERE owner_id=$1 AND id=ANY($2::uuid[]) FOR SHARE",
}


async def _editable(conn: Connection, user: UUID, key: UUID, expected: int) -> str:
    row = await conn.fetchrow(_LOCK, user, key)
    if row is None:
        raise Missing
    if row["version"] != expected:
        raise Stale
    return str(row["kind"])


async def _validate(conn: Connection, user: UUID, packet: Packet) -> None:
    if (
        packet.to_device is not None
        and await conn.fetchval(_DEVICE, user, packet.to_device) is None
    ):
        raise Missing
    for kind, query in _TARGETS.items():
        keys = [r.id for r in packet.refs if r.kind == kind]
        if keys and len(await conn.fetch(query, user, keys)) != len(keys):
            raise Missing
    if packet.layout:
        layout = packet.layout.draft("Snapshot")
        try:
            await _check_scope(conn, user, layout.scope_id)
            await _check_targets(conn, user, layout.scope_id, validate_layout(layout))
        except LayoutUnavailable:
            raise Missing from None


class PostgresContinuityStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def templates(self, ctx: TenantContext, after: UUID | None, limit: int) -> list[Template]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_LIST, ctx.user_id, _GLOBAL, after, max(1, min(limit, 51)))
            return [Template.model_validate(dict(row)) for row in rows]

    @tenant_query
    async def get(
        self, ctx: TenantContext, key: UUID, *, work: UnitOfWork | None = None
    ) -> Template:
        async with self._db.unit_of_work(ctx, work) as unit:
            row = await unit.connection_for(self._db, ctx).fetchrow(_GET, ctx.user_id, _GLOBAL, key)
            if row is None:
                raise Missing
            return Template.model_validate(dict(row))

    @tenant_query
    async def save(
        self,
        ctx: TenantContext,
        key: UUID,
        draft: Draft,
        expected: int | None,
        *,
        work: UnitOfWork | None = None,
    ) -> Template:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            if (
                expected is not None
                and await _editable(conn, ctx.user_id, key, expected) != draft.kind
            ):
                raise Stale
            row = await conn.fetchrow(
                _INSERT if expected is None else _UPDATE,
                ctx.user_id,
                key,
                draft.name,
                draft.body,
                draft.kind,
            )
            assert row is not None
            return Template.model_validate(dict(row))

    @tenant_query
    async def delete(
        self, ctx: TenantContext, key: UUID, expected: int, *, work: UnitOfWork | None = None
    ) -> None:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            await _editable(conn, ctx.user_id, key, expected)
            await conn.execute(_DELETE, ctx.user_id, key)

    @tenant_query
    async def instances(
        self, ctx: TenantContext, before: UUID | None, limit: int
    ) -> list[Instance]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_COPIES, ctx.user_id, _GLOBAL, before, max(1, min(limit, 51)))
            return [Instance.model_validate(dict(row)) for row in rows]

    @tenant_query
    async def remember(
        self, ctx: TenantContext, instance: Instance, *, work: UnitOfWork | None = None
    ) -> None:
        async with self._db.unit_of_work(ctx, work) as unit:
            i = instance
            found = await unit.connection_for(self._db, ctx).fetchval(
                _COPY,
                ctx.user_id,
                i.id,
                i.name,
                i.created_at,
                _GLOBAL,
                i.template_id,
                i.version,
                i.kind,
                i.body,
            )
            if found is None:
                raise Stale

    @tenant_query
    async def forget(
        self, ctx: TenantContext, key: UUID, *, work: UnitOfWork | None = None
    ) -> None:
        async with self._db.unit_of_work(ctx, work) as unit:
            if await unit.connection_for(self._db, ctx).fetchval(_FORGET, ctx.user_id, key) is None:
                raise Missing

    @tenant_query
    async def transfer(
        self, ctx: TenantContext, handoff: Handoff, *, work: UnitOfWork | None = None
    ) -> None:
        async with self._db.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._db, ctx)
            p = handoff.packet
            await _validate(conn, ctx.user_id, p)
            if p.to_device is not None:
                await conn.execute(
                    _TRANSFER,
                    ctx.user_id,
                    handoff.id,
                    p.to_device,
                    p.model_dump(mode="json"),
                    handoff.created_at,
                )

    @tenant_query
    async def handoff(self, ctx: TenantContext, key: UUID) -> Handoff:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_HANDOFF, ctx.user_id, key)
            if row is None:
                raise Missing
            h = Handoff.model_validate(dict(row))
            await _validate(conn, ctx.user_id, h.packet)
            return h

    @tenant_query
    async def withdraw(
        self, ctx: TenantContext, key: UUID, *, work: UnitOfWork | None = None
    ) -> None:
        async with self._db.unit_of_work(ctx, work) as unit:
            if (
                await unit.connection_for(self._db, ctx).fetchval(_WITHDRAW, ctx.user_id, key)
                is None
            ):
                raise Missing
