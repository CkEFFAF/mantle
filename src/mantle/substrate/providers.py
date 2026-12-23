"""PostgreSQL provider accounts (tenant rows) and instance accounts (admin functions)."""

import json
from datetime import datetime
from typing import cast
from uuid import UUID

import asyncpg
from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .database import Database
from .events import PostgresEventLog
from .protocol import UnitOfWork
from .providers_protocol import (
    AccountChanges,
    AccountConflict,
    AccountDraft,
    AccountNotFound,
    AccountStatus,
    Adapter,
    CatalogModel,
    ProviderAccount,
    SealedSecret,
    provider_event,
)
from .registry import tenant_query

_INSERT = """
    INSERT INTO public.provider_accounts (
      id, owner_kind, owner_id, adapter, label, base_url, credential_ciphertext, credential_kid,
      masked_hint, allowed, created_at, updated_at, note
    ) VALUES ($1, 'user', $2, $3, $4, $5, $6, $7, $8, $9, $10, $10, $11)
    RETURNING id, adapter, label, base_url, masked_hint, allowed, status, last_checked_at,
      version, updated_at, note
"""
_OWN = """
    SELECT id, adapter, label, base_url, masked_hint, allowed, status, last_checked_at,
      version, updated_at, note
    FROM public.provider_accounts ORDER BY label, id
"""
_GET = """
    SELECT id, adapter, label, base_url, masked_hint, allowed, status, last_checked_at,
      version, updated_at, note
    FROM public.provider_accounts WHERE id = $1
"""
_UPDATE = """
    UPDATE public.provider_accounts SET
      label = $3, base_url = $4, credential_ciphertext = COALESCE($5, credential_ciphertext),
      credential_kid = COALESCE($6, credential_kid), masked_hint = COALESCE($7, masked_hint),
      allowed = $8, status = CASE WHEN $5::bytea IS NULL THEN status ELSE 'unchecked' END,
      version = version + 1, updated_at = $9, note = $10
    WHERE id = $1 AND version = $2
    RETURNING id, adapter, label, base_url, masked_hint, allowed, status, last_checked_at,
      version, updated_at, note
"""
_VERSION = "SELECT version FROM public.provider_accounts WHERE id = $1"
_DELETE = "DELETE FROM public.provider_accounts WHERE id = $1 RETURNING adapter"
_DELETE_CHOICES = "DELETE FROM public.model_enablement WHERE account_id = $1"
_OWN_SECRET = """
    SELECT id, adapter, label, base_url, masked_hint, allowed, status, last_checked_at,
      version, updated_at, note, credential_ciphertext, credential_kid
    FROM public.provider_accounts WHERE id = $1
"""
_OWN_STATUS = """
    UPDATE public.provider_accounts SET status = $2, last_checked_at = $3 WHERE id = $1
"""
_INSTANCE_FOR = "SELECT * FROM admin.instance_accounts($1, $2::uuid[])"
_INSTANCE_SECRET = "SELECT * FROM admin.instance_credential($1, $2, $3::uuid[])"
_INSTANCE_ALL = "SELECT * FROM admin.list_instance_accounts()"
_INSTANCE_PUT = "SELECT admin.put_instance_account($1, $2, $3, $4, $5, $6, $7, $8, $9)"
_INSTANCE_UPDATE = "SELECT admin.update_instance_account($1, $2, $3, $4, $5, $6, $7, $8)"
_INSTANCE_DELETE = "SELECT admin.delete_instance_account($1)"
_INSTANCE_STATUS = "SELECT admin.set_instance_status($1, $2, $3)"
_MODELS = "SELECT * FROM admin.list_models()"
_UPSERT_MODEL = "SELECT admin.upsert_model($1, $2, $3, $4, $5)"
_SET_ENABLED = """
    INSERT INTO public.model_enablement (owner_kind, owner_id, account_id, model, enabled, updated_at)
    VALUES ('user', $1, $2, $3, $4, $5)
    ON CONFLICT (owner_id, account_id, model) DO UPDATE
    SET enabled = EXCLUDED.enabled, updated_at = EXCLUDED.updated_at
"""
_ENABLED = "SELECT account_id, model, enabled FROM public.model_enablement"


def _json(value: object) -> JsonObject:
    return cast(JsonObject, json.loads(value) if isinstance(value, str) else value)


def _own(row: asyncpg.Record) -> ProviderAccount:
    return ProviderAccount(
        id=row["id"],
        kind="user",
        adapter=cast(Adapter, row["adapter"]),
        label=row["label"],
        base_url=row["base_url"],
        masked_hint=row["masked_hint"],
        status=cast(AccountStatus, row["status"]),
        last_checked_at=row["last_checked_at"],
        updated_at=row["updated_at"],
        allowed=_json(row["allowed"]),
        version=row["version"],
        note=row["note"],
    )


def _instance(row: asyncpg.Record, *, with_allowed: bool = False) -> ProviderAccount:
    return ProviderAccount(
        id=row["id"],
        kind="instance",
        adapter=cast(Adapter, row["adapter"]),
        label=row["label"],
        base_url=row["base_url"],
        masked_hint=row["masked_hint"],
        status=cast(AccountStatus, row["status"]),
        last_checked_at=row["last_checked_at"],
        updated_at=row["updated_at"],
        allowed=_json(row["allowed"]) if with_allowed else {},
    )


class PostgresProviderStore:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._events = events

    @tenant_query
    async def create(
        self,
        ctx: TenantContext,
        draft: AccountDraft,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> ProviderAccount:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            row = await conn.fetchrow(
                _INSERT,
                draft.id,
                ctx.user_id,
                draft.adapter,
                draft.label,
                draft.base_url,
                draft.secret.ciphertext,
                draft.secret.kid,
                draft.masked_hint,
                draft.allowed,
                now,
                draft.note,
            )
            assert row is not None
            await self._events.append(
                ctx, provider_event(ctx, draft.id, "provider.created", draft.adapter), uow=unit
            )
            return _own(row)

    @tenant_query
    async def list_accounts(self, ctx: TenantContext) -> list[ProviderAccount]:
        async with self._database.tenant_transaction(ctx) as conn:
            own = [_own(row) for row in await conn.fetch(_OWN)]
            offered = await conn.fetch(_INSTANCE_FOR, ctx.user_id, list(ctx.group_ids))
        return own + [_instance(row) for row in offered]

    @tenant_query
    async def get(self, ctx: TenantContext, account_id: UUID) -> ProviderAccount | None:
        for account in await self.list_accounts(ctx):
            if account.id == account_id:
                return account
        return None

    @tenant_query
    async def update(
        self,
        ctx: TenantContext,
        account_id: UUID,
        changes: AccountChanges,
        expected_version: int,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> ProviderAccount:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            current_row = await conn.fetchrow(_GET, account_id)
            if current_row is None:
                raise AccountNotFound
            current = _own(current_row)
            secret = changes.secret
            row = await conn.fetchrow(
                _UPDATE,
                account_id,
                expected_version,
                current.label if changes.label is None else changes.label,
                current.base_url if changes.base_url is None else changes.base_url,
                None if secret is None else secret.ciphertext,
                None if secret is None else secret.kid,
                changes.masked_hint,
                current.allowed if changes.allowed is None else changes.allowed,
                now,
                current.note if changes.note is None else changes.note,
            )
            if row is None:
                raise AccountConflict(int(await conn.fetchval(_VERSION, account_id)))
            await self._events.append(
                ctx, provider_event(ctx, account_id, "provider.updated", current.adapter), uow=unit
            )
            return _own(row)

    @tenant_query
    async def delete(
        self, ctx: TenantContext, account_id: UUID, *, work: UnitOfWork | None = None
    ) -> None:
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            adapter = await conn.fetchval(_DELETE, account_id)
            if adapter is None:
                raise AccountNotFound
            await conn.execute(_DELETE_CHOICES, account_id)
            await self._events.append(
                ctx, provider_event(ctx, account_id, "provider.deleted", adapter), uow=unit
            )

    @tenant_query
    async def credential(
        self, ctx: TenantContext, account_id: UUID
    ) -> tuple[ProviderAccount, SealedSecret]:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_OWN_SECRET, account_id)
            if row is not None:
                return _own(row), SealedSecret(row["credential_ciphertext"], row["credential_kid"])
            sealed = await conn.fetchrow(
                _INSTANCE_SECRET, account_id, ctx.user_id, list(ctx.group_ids)
            )
            if sealed is None:
                raise AccountNotFound
            offered = [
                _instance(r)
                for r in await conn.fetch(_INSTANCE_FOR, ctx.user_id, list(ctx.group_ids))
                if r["id"] == account_id
            ]
        if not offered:
            raise AccountNotFound
        return offered[0], SealedSecret(sealed["credential_ciphertext"], sealed["credential_kid"])

    @tenant_query
    async def set_status(
        self, ctx: TenantContext, account_id: UUID, status: AccountStatus, now: datetime
    ) -> None:
        async with self._database.tenant_transaction(ctx) as conn:
            if await conn.execute(_OWN_STATUS, account_id, status, now) == "UPDATE 0":
                raise AccountNotFound

    @tenant_query
    async def set_enabled(
        self, ctx: TenantContext, account_id: UUID, model: str, enabled: bool, now: datetime
    ) -> None:
        if await self.get(ctx, account_id) is None:
            raise AccountNotFound
        async with self._database.tenant_transaction(ctx) as conn:
            await conn.execute(_SET_ENABLED, ctx.user_id, account_id, model, enabled, now)

    @tenant_query
    async def enabled(self, ctx: TenantContext) -> dict[tuple[UUID, str], bool]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_ENABLED)
        return {(row["account_id"], row["model"]): row["enabled"] for row in rows}


class PostgresInstanceProviderStore:
    """Only reachable from administrator routes; callers check the principal first."""

    def __init__(self, database: Database) -> None:
        self._database = database

    async def list_instance(self) -> list[ProviderAccount]:
        async with self._database.unscoped_transaction() as conn:
            rows = await conn.fetch(_INSTANCE_ALL)
        return [_instance(row, with_allowed=True) for row in rows]

    async def put_instance(self, draft: AccountDraft, now: datetime) -> None:
        async with self._database.unscoped_transaction() as conn:
            await conn.execute(
                _INSTANCE_PUT,
                draft.id,
                draft.adapter,
                draft.label,
                draft.base_url,
                draft.secret.ciphertext,
                draft.secret.kid,
                draft.masked_hint,
                draft.allowed,
                now,
            )

    async def update_instance(
        self, account_id: UUID, changes: AccountChanges, now: datetime
    ) -> bool:
        secret = changes.secret
        async with self._database.unscoped_transaction() as conn:
            return bool(
                await conn.fetchval(
                    _INSTANCE_UPDATE,
                    account_id,
                    changes.label,
                    changes.base_url,
                    None if secret is None else secret.ciphertext,
                    None if secret is None else secret.kid,
                    changes.masked_hint,
                    changes.allowed,
                    now,
                )
            )

    async def delete_instance(self, account_id: UUID) -> bool:
        async with self._database.unscoped_transaction() as conn:
            return bool(await conn.fetchval(_INSTANCE_DELETE, account_id))

    async def set_instance_status(
        self, account_id: UUID, status: AccountStatus, now: datetime
    ) -> None:
        async with self._database.unscoped_transaction() as conn:
            await conn.execute(_INSTANCE_STATUS, account_id, status, now)

    async def list_models(self) -> list[CatalogModel]:
        async with self._database.unscoped_transaction() as conn:
            rows = await conn.fetch(_MODELS)
        return [
            CatalogModel(
                cast(Adapter, row["adapter"]),
                row["model"],
                _json(row["info"]),
                cast(
                    list[JsonValue],
                    json.loads(row["prices"]) if isinstance(row["prices"], str) else row["prices"],
                ),
                row["refreshed_at"],
            )
            for row in rows
        ]

    async def upsert_model(self, model: CatalogModel) -> None:
        async with self._database.unscoped_transaction() as conn:
            await conn.execute(
                _UPSERT_MODEL,
                model.adapter,
                model.model,
                model.info,
                model.prices,
                model.refreshed_at,
            )


async def embedding_accounts_exist(database: Database) -> bool:
    """Whether anyone connected an account for embeddings; says nothing about whom."""
    async with database.unscoped_transaction() as conn:
        return bool(await conn.fetchval("SELECT admin.embedding_accounts_exist()"))
