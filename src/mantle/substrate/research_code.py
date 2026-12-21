"""Codebase card store (0079). Fixed statements only."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from mantle.core.tenancy import TenantContext

from .database import Database
from .registry import tenant_query
from .research_code_protocol import CodeCard, CodeCardConflict, CodeCardNotFound, check_card

_C = "repo_id,commit,card,excerpts,summary,summary_by,scanned_at,version,updated_at"
_GET = "SELECT " + _C + " FROM public.research_code_cards WHERE owner_id=$1 AND repo_id=$2"
_NEW = (
    "INSERT INTO public.research_code_cards(owner_kind,owner_id,repo_id,commit,card,excerpts,summary,summary_by,scanned_at,updated_at)"
    " VALUES ('user',$1,$2,$3,$4,$5,$6,$7,$8,$9) RETURNING " + _C
)
_SET = (
    "UPDATE public.research_code_cards SET commit=$3,card=$4,excerpts=$5,summary=$6,summary_by=$7,scanned_at=$8,"
    "updated_at=$9,version=version+1 WHERE owner_id=$1 AND repo_id=$2 AND version=$10 RETURNING "
    + _C
)
_VER = "SELECT version FROM public.research_code_cards WHERE owner_id=$1 AND repo_id=$2"


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _card(r: asyncpg.Record) -> CodeCard:
    return CodeCard(
        r["repo_id"],
        r["commit"],
        _json(r["card"]) or {},
        _json(r["excerpts"]) or {},
        r["summary"],
        _json(r["summary_by"]) or {},
        r["scanned_at"],
        r["version"],
        r["updated_at"],
    )


class PostgresCodeCardStore:
    def __init__(self, database: Database) -> None:
        self._db = database

    @tenant_query
    async def get(self, ctx: TenantContext, repo_id: UUID) -> CodeCard:
        async with self._db.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, ctx.user_id, repo_id)
        if row is None:
            raise CodeCardNotFound
        return _card(row)

    @tenant_query
    async def save(
        self, ctx: TenantContext, card: CodeCard, now: datetime, *, expected: int | None = None
    ) -> CodeCard:
        check_card(card)
        values = (
            card.commit,
            dict(card.card),
            dict(card.excerpts),
            card.summary,
            dict(card.summary_by),
            card.scanned_at,
        )
        async with self._db.tenant_transaction(ctx) as conn:
            if expected is None:
                try:
                    row = await conn.fetchrow(_NEW, ctx.user_id, card.repo_id, *values, now)
                except asyncpg.UniqueViolationError:
                    raise CodeCardConflict(
                        int(await conn.fetchval(_VER, ctx.user_id, card.repo_id) or 0)
                    ) from None
                except asyncpg.ForeignKeyViolationError:
                    raise CodeCardNotFound from None
            else:
                row = await conn.fetchrow(_SET, ctx.user_id, card.repo_id, *values, now, expected)
                if row is None:
                    current = await conn.fetchval(_VER, ctx.user_id, card.repo_id)
                    if current is None:
                        raise CodeCardNotFound
                    raise CodeCardConflict(int(current))
        assert row is not None
        return _card(row)
