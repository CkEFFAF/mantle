"""Model provider accounts, the model catalog and per-user model choices."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import JsonValue

from mantle.core import context
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .events_protocol import EventActor, EventDraft
from .protocol import Owner, UnitOfWork

type ChatAdapter = Literal["openai_compat", "openai", "deepseek", "opencode_go", "anthropic"]
# Cloudflare accounts only serve semantic search; they offer no chat models.
type Adapter = Literal[
    "openai_compat", "openai", "deepseek", "opencode_go", "anthropic", "cloudflare"
]
type AccountStatus = Literal["unchecked", "ok", "invalid", "unreachable"]
type AccountKind = Literal["user", "instance"]
ADAPTERS: tuple[Adapter, ...] = ("openai_compat", "openai", "deepseek", "opencode_go", "anthropic")


class AccountNotFound(LookupError):
    """The account does not exist or is not available to the caller."""


class AccountConflict(ValueError):
    def __init__(self, current: int) -> None:
        super().__init__("Provider account version conflict")
        self.current = current


@dataclass(frozen=True, slots=True)
class SealedSecret:
    """A credential encrypted with the instance data key; ``kid`` names the key version."""

    ciphertext: bytes = field(repr=False)
    kid: str


@dataclass(frozen=True, slots=True)
class ProviderAccount:
    id: UUID
    kind: AccountKind
    adapter: Adapter
    label: str
    base_url: str | None
    masked_hint: str
    status: AccountStatus
    last_checked_at: datetime | None
    updated_at: datetime
    allowed: JsonObject = field(default_factory=dict)
    version: int = 1
    note: str = ""


@dataclass(frozen=True, slots=True)
class AccountDraft:
    id: UUID
    adapter: Adapter
    label: str
    base_url: str | None
    secret: SealedSecret
    masked_hint: str
    allowed: JsonObject = field(default_factory=dict)
    note: str = ""


@dataclass(frozen=True, slots=True)
class AccountChanges:
    label: str | None = None
    base_url: str | None = None
    secret: SealedSecret | None = None
    masked_hint: str | None = None
    allowed: JsonObject | None = None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class CatalogModel:
    adapter: Adapter
    model: str
    info: dict[str, JsonValue]
    prices: list[JsonValue]
    refreshed_at: datetime


def mask(secret: str) -> str:
    """Show enough of a key to recognise it: a short prefix and the last four characters."""
    tail = secret[-4:] if len(secret) >= 12 else ""
    head = secret[:3] if len(secret) >= 12 and secret[:3].isascii() else ""
    return f"{head}…{tail}" if tail else "…"


def provider_event(
    ctx: TenantContext, account_id: UUID, event_type: str, adapter: str
) -> EventDraft:
    request_id = context.request_id.get()
    return EventDraft(
        Owner.user(ctx.user_id),
        EventActor("user", ctx.user_id, "session"),
        event_type,
        {"user_id": str(ctx.user_id), "account_id": str(account_id), "adapter": adapter},
        request_id=UUID(request_id) if request_id else None,
    )


class ProviderStore(Protocol):
    async def create(
        self,
        ctx: TenantContext,
        draft: AccountDraft,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> ProviderAccount: ...

    async def list_accounts(self, ctx: TenantContext) -> list[ProviderAccount]:
        """The caller's own accounts, then instance accounts offered to them."""
        ...

    async def get(self, ctx: TenantContext, account_id: UUID) -> ProviderAccount | None: ...

    async def update(
        self,
        ctx: TenantContext,
        account_id: UUID,
        changes: AccountChanges,
        expected_version: int,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> ProviderAccount: ...

    async def delete(
        self, ctx: TenantContext, account_id: UUID, *, work: UnitOfWork | None = None
    ) -> None: ...

    async def credential(
        self, ctx: TenantContext, account_id: UUID
    ) -> tuple[ProviderAccount, SealedSecret]:
        """The sealed credential of an own account or an instance account offered to ctx."""
        ...

    async def set_status(
        self, ctx: TenantContext, account_id: UUID, status: AccountStatus, now: datetime
    ) -> None: ...

    async def set_enabled(
        self, ctx: TenantContext, account_id: UUID, model: str, enabled: bool, now: datetime
    ) -> None: ...

    async def enabled(self, ctx: TenantContext) -> dict[tuple[UUID, str], bool]: ...


class InstanceProviderStore(Protocol):
    """Administrator operations on instance accounts and the model catalog."""

    async def list_instance(self) -> list[ProviderAccount]: ...

    async def put_instance(self, draft: AccountDraft, now: datetime) -> None: ...

    async def delete_instance(self, account_id: UUID) -> bool: ...

    async def set_instance_status(
        self, account_id: UUID, status: AccountStatus, now: datetime
    ) -> None: ...

    async def list_models(self) -> list[CatalogModel]: ...

    async def upsert_model(self, model: CatalogModel) -> None: ...
