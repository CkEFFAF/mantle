"""In-memory provider accounts, instance accounts and catalog."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .events_fakes import InMemoryEventLog, _MemoryUnitOfWork
from .protocol import UnitOfWork
from .providers_protocol import (
    AccountChanges,
    AccountConflict,
    AccountDraft,
    AccountNotFound,
    AccountStatus,
    CatalogModel,
    ProviderAccount,
    SealedSecret,
    provider_event,
)


@dataclass(slots=True)
class _Stored:
    owner: UUID | None
    account: ProviderAccount
    secret: SealedSecret


def _offered(account: ProviderAccount, ctx: TenantContext) -> bool:
    allowed = account.allowed
    users = allowed.get("users", [])
    groups = allowed.get("groups", [])
    return (
        allowed.get("everyone") is True
        or (isinstance(users, list) and str(ctx.user_id) in users)
        or (isinstance(groups, list) and any(str(g) in groups for g in ctx.group_ids))
    )


class InMemoryProviderStore:
    def __init__(self, events: InMemoryEventLog) -> None:
        self._events = events
        self._accounts: dict[UUID, _Stored] = {}
        self._enabled: dict[tuple[UUID, UUID, str], bool] = {}
        self._models: dict[tuple[str, str], CatalogModel] = {}

    @asynccontextmanager
    async def _work(
        self, ctx: TenantContext, work: UnitOfWork | None
    ) -> AsyncIterator[_MemoryUnitOfWork]:
        if work is not None:
            yield self._events._check_unit(ctx, work)
        else:
            async with self._events._unit_of_work(ctx) as unit:
                yield unit

    def _own(self, ctx: TenantContext, account_id: UUID) -> _Stored:
        stored = self._accounts.get(account_id)
        if stored is None or stored.owner != ctx.user_id:
            raise AccountNotFound
        return stored

    @staticmethod
    def _public(account: ProviderAccount) -> ProviderAccount:
        return replace(account, allowed={}) if account.kind == "instance" else account

    async def create(
        self,
        ctx: TenantContext,
        draft: AccountDraft,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> ProviderAccount:
        async with self._work(ctx, work) as unit:
            account = ProviderAccount(
                draft.id,
                "user",
                draft.adapter,
                draft.label,
                draft.base_url,
                draft.masked_hint,
                "unchecked",
                None,
                now,
                dict(draft.allowed),
                1,
                draft.note,
            )
            self._events._append(
                unit, provider_event(ctx, draft.id, "provider.created", draft.adapter)
            )
            self._accounts[draft.id] = _Stored(ctx.user_id, account, draft.secret)

            def undo() -> None:
                self._accounts.pop(draft.id, None)

            unit.undo.append(undo)
            return account

    async def list_accounts(self, ctx: TenantContext) -> list[ProviderAccount]:
        own = sorted(
            (s.account for s in self._accounts.values() if s.owner == ctx.user_id),
            key=lambda a: (a.label, a.id),
        )
        offered = sorted(
            (
                self._public(s.account)
                for s in self._accounts.values()
                if s.owner is None and _offered(s.account, ctx)
            ),
            key=lambda a: (a.label, a.id),
        )
        return own + offered

    async def get(self, ctx: TenantContext, account_id: UUID) -> ProviderAccount | None:
        return next((a for a in await self.list_accounts(ctx) if a.id == account_id), None)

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
        async with self._work(ctx, work) as unit:
            stored = self._own(ctx, account_id)
            current = stored.account
            if current.version != expected_version:
                raise AccountConflict(current.version)
            account = replace(
                current,
                label=current.label if changes.label is None else changes.label,
                base_url=current.base_url if changes.base_url is None else changes.base_url,
                masked_hint=changes.masked_hint or current.masked_hint,
                allowed=current.allowed if changes.allowed is None else changes.allowed,
                status="unchecked" if changes.secret is not None else current.status,
                note=current.note if changes.note is None else changes.note,
                version=current.version + 1,
                updated_at=now,
            )
            previous = _Stored(stored.owner, stored.account, stored.secret)
            self._events._append(
                unit, provider_event(ctx, account_id, "provider.updated", current.adapter)
            )
            stored.account = account
            stored.secret = changes.secret or stored.secret

            def undo() -> None:
                self._accounts[account_id] = previous

            unit.undo.append(undo)
            return account

    async def delete(
        self, ctx: TenantContext, account_id: UUID, *, work: UnitOfWork | None = None
    ) -> None:
        async with self._work(ctx, work) as unit:
            stored = self._own(ctx, account_id)
            self._events._append(
                unit, provider_event(ctx, account_id, "provider.deleted", stored.account.adapter)
            )
            del self._accounts[account_id]
            for key in [k for k in self._enabled if k[0] == ctx.user_id and k[1] == account_id]:
                del self._enabled[key]

            def undo() -> None:
                self._accounts[account_id] = stored

            unit.undo.append(undo)

    async def credential(
        self, ctx: TenantContext, account_id: UUID
    ) -> tuple[ProviderAccount, SealedSecret]:
        stored = self._accounts.get(account_id)
        if stored is None:
            raise AccountNotFound
        if stored.owner == ctx.user_id:
            return stored.account, stored.secret
        if stored.owner is None and _offered(stored.account, ctx):
            return self._public(stored.account), stored.secret
        raise AccountNotFound

    async def set_status(
        self, ctx: TenantContext, account_id: UUID, status: AccountStatus, now: datetime
    ) -> None:
        stored = self._own(ctx, account_id)
        stored.account = replace(stored.account, status=status, last_checked_at=now)

    async def set_enabled(
        self, ctx: TenantContext, account_id: UUID, model: str, enabled: bool, now: datetime
    ) -> None:
        if await self.get(ctx, account_id) is None:
            raise AccountNotFound
        self._enabled[(ctx.user_id, account_id, model)] = enabled

    async def enabled(self, ctx: TenantContext) -> dict[tuple[UUID, str], bool]:
        return {
            (account, model): on
            for (user, account, model), on in self._enabled.items()
            if user == ctx.user_id
        }

    # Instance operations share this fake's state.

    async def list_instance(self) -> list[ProviderAccount]:
        found = [s.account for s in self._accounts.values() if s.owner is None]
        return sorted(found, key=lambda a: (a.label, a.id))

    async def put_instance(self, draft: AccountDraft, now: datetime) -> None:
        account = ProviderAccount(
            draft.id,
            "instance",
            draft.adapter,
            draft.label,
            draft.base_url,
            draft.masked_hint,
            "unchecked",
            None,
            now,
            dict(draft.allowed),
        )
        self._accounts[draft.id] = _Stored(None, account, draft.secret)

    async def update_instance(
        self, account_id: UUID, changes: AccountChanges, now: datetime
    ) -> bool:
        stored = self._accounts.get(account_id)
        if stored is None or stored.owner is not None:
            return False
        current = stored.account
        stored.account = replace(
            current,
            label=changes.label or current.label,
            base_url=changes.base_url or current.base_url,
            masked_hint=changes.masked_hint or current.masked_hint,
            allowed=current.allowed if changes.allowed is None else changes.allowed,
            status="unchecked" if changes.secret is not None else current.status,
            updated_at=now,
        )
        stored.secret = changes.secret or stored.secret
        return True

    async def delete_instance(self, account_id: UUID) -> bool:
        stored = self._accounts.get(account_id)
        if stored is None or stored.owner is not None:
            return False
        del self._accounts[account_id]
        return True

    async def set_instance_status(
        self, account_id: UUID, status: AccountStatus, now: datetime
    ) -> None:
        stored = self._accounts.get(account_id)
        if stored is not None and stored.owner is None:
            stored.account = replace(stored.account, status=status, last_checked_at=now)

    async def list_models(self) -> list[CatalogModel]:
        return [self._models[key] for key in sorted(self._models)]

    async def upsert_model(self, model: CatalogModel) -> None:
        self._models[(model.adapter, model.model)] = model
