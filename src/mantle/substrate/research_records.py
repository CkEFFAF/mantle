"""Experiment-record store (0078). Fixed statements only."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Database
from .registry import tenant_query
from .research_records_protocol import (
    ExpRecord,
    ExpRecordConflict,
    Subject,
    check_notes,
    check_spec,
)

_R = "scope_id,subject,subject_key,spec,inherit_config,version,updated_at,notes"
_GET = (
    "SELECT "
    + _R
    + " FROM public.research_records WHERE owner_id=$1 AND scope_id=$2 AND subject=$3 AND subject_key=$4"
)
_MANY = (
    "SELECT " + _R + " FROM public.research_records WHERE owner_id=$1 AND scope_id=$2"
    " AND subject IN ('idea','variant') AND subject_key=ANY($3::text[]) LIMIT 1000"
)
_NEW = (
    "INSERT INTO public.research_records(owner_kind,owner_id,scope_id,subject,subject_key,spec,inherit_config,updated_at,notes)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8) RETURNING " + _R
)
_SET = (
    "UPDATE public.research_records SET spec=$5,inherit_config=$6,updated_at=$7,version=version+1"
    " WHERE owner_id=$1 AND scope_id=$2 AND subject=$3 AND subject_key=$4 AND version=$8 RETURNING "
    + _R
)
_VER = "SELECT version FROM public.research_records WHERE owner_id=$1 AND scope_id=$2 AND subject=$3 AND subject_key=$4"


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _key(subject: Subject, subject_id: UUID | None) -> str:
    return "project" if subject == "project" else str(subject_id)


def _record(r: asyncpg.Record) -> ExpRecord:
    key = r["subject_key"]
    return ExpRecord(
        r["scope_id"],
        r["subject"],
        None if key == "project" else UUID(key),
        _json(r["spec"]) or {},
        r["inherit_config"],
        version=r["version"],
        updated_at=r["updated_at"],
        notes=_json(r["notes"]) or {},
    )


class PostgresExpRecordStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def get(
        self, ctx: TenantContext, scope_id: str, subject: Subject, subject_id: UUID | None
    ) -> ExpRecord | None:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(
                _GET, ctx.user_id, scope_id, subject, _key(subject, subject_id)
            )
        return _record(row) if row else None

    @tenant_query
    async def save(
        self, ctx: TenantContext, record: ExpRecord, now: datetime, *, expected: int | None = None
    ) -> ExpRecord:
        check_spec(record.spec)
        check_notes(record.notes)
        key = _key(record.subject, record.subject_id)
        async with self._db.tenant_transaction(ctx) as conn:
            if expected is None:
                try:
                    row = await conn.fetchrow(
                        _NEW,
                        ctx.user_id,
                        record.scope_id,
                        record.subject,
                        key,
                        dict(record.spec),
                        record.inherit_config,
                        now,
                        dict(record.notes),
                    )
                except asyncpg.UniqueViolationError:
                    current = await conn.fetchval(
                        _VER, ctx.user_id, record.scope_id, record.subject, key
                    )
                    raise ExpRecordConflict(int(current or 0)) from None
            else:
                row = await conn.fetchrow(
                    _SET,
                    ctx.user_id,
                    record.scope_id,
                    record.subject,
                    key,
                    dict(record.spec),
                    record.inherit_config,
                    now,
                    expected,
                    dict(record.notes),
                )
                if row is None:
                    current = await conn.fetchval(
                        _VER, ctx.user_id, record.scope_id, record.subject, key
                    )
                    raise ExpRecordConflict(int(current or 0))
        assert row is not None
        return _record(row)

    @tenant_query
    async def many(
        self, ctx: TenantContext, scope_id: str, subject_ids: list[UUID]
    ) -> list[ExpRecord]:
        async with self._db.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_MANY, ctx.user_id, scope_id, [str(i) for i in subject_ids])
        return [_record(r) for r in rows]
