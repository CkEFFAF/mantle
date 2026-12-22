"""Personal workspace defaults and ordered bot memberships (m35 §§2.1, 4.1)."""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .bots_protocol import Bot, bot_scope
from .protocol import UnitOfWork

BUILTINS = frozenset({"research", "learning", "daily"})
CUSTOM_KEY = re.compile(r"c-[a-z0-9-]{0,23}[a-z0-9]")
MAX_CUSTOM = 8
ICONS = frozenset(
    {
        "research",
        "learning",
        "daily",
        "folder",
        "book",
        "flask",
        "calendar",
        "code",
        "star",
        "briefcase",
        "grid",
    }
)


class NotFound(LookupError):
    """No matching owned workspace, scope or bot."""


class VersionConflict(ValueError):
    """The submitted revision is stale or the key is taken."""


class LimitExceeded(ValueError):
    """The user has reached the custom workspace limit."""


class InvalidSetting(ValueError):
    """Invalid workspace definition or attempt to delete a built-in."""


@dataclass(frozen=True, slots=True)
class WorkspaceBot:
    bot_id: UUID
    primary: bool = False
    idx: int = 0
    pending: int = 0
    running: int = 0
    automations: int = 0


@dataclass(frozen=True, slots=True)
class Workspace:
    id: UUID
    key: str
    scope_id: str
    title: str
    icon: str
    idx: int
    hidden: bool
    settings: JsonObject
    version: int
    bots: tuple[WorkspaceBot, ...] = ()


def validate_workspace(owner: UUID, item: Workspace) -> None:
    if item.scope_id != f"user:{owner}/domain:{item.key}":
        raise NotFound
    if (
        (item.key not in BUILTINS and CUSTOM_KEY.fullmatch(item.key) is None)
        or not item.title.strip()
        or len(item.title) > 20
        or item.icon not in ICONS
        or not 0 <= item.idx <= 2**31 - 1
        or len(json.dumps(item.settings, ensure_ascii=False).encode()) > 512 * 1024
    ):
        raise InvalidSetting


def validate_defaults(defaults: tuple[Workspace, ...]) -> None:
    if len(defaults) != len(BUILTINS) or {w.key for w in defaults} != BUILTINS:
        raise InvalidSetting
    primary = [b.bot_id for w in defaults for b in w.bots if b.primary]
    if len(primary) != len(set(primary)):
        raise InvalidSetting


def ordered_bots(bots: tuple[WorkspaceBot, ...]) -> tuple[WorkspaceBot, ...]:
    """Rebuild order from the submitted array. Activity counters are read-only."""
    if len({bot.bot_id for bot in bots}) != len(bots):
        raise InvalidSetting
    return tuple(WorkspaceBot(b.bot_id, b.primary, idx) for idx, b in enumerate(bots))


def utc_day(at: datetime) -> tuple[datetime, datetime]:
    start = at.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def within_automation_budget(
    settings: JsonObject,
    spent: Decimal,
    unknown: bool,
) -> bool:
    """Only USD estimates can be compared to a USD cent limit, with no rounding."""
    if settings.get("automation.paused") is True:
        return False
    limit = settings.get("budget.daily_cents")
    return limit is None or (
        type(limit) is int and not unknown and spent.is_finite() and spent * 100 < limit
    )


class WorkspaceStore(Protocol):
    async def keys_for_bot(self, ctx: TenantContext, bot_id: UUID) -> tuple[str, ...] | None:
        """Primary first. Only an account without persisted workspaces returns None."""

    async def settings_for_bot(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        scope_id: str | None = None,
        *,
        work: UnitOfWork | None = None,
    ) -> JsonObject:
        """Read explicit settings only. Unrelated scopes never inherit a primary workspace."""

    async def automation_allowed(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        at: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> bool:
        """Check each membership when a background trigger has no target domain."""

    async def list_workspaces(self, ctx: TenantContext) -> list[Workspace]: ...

    async def ensure(
        self, ctx: TenantContext, defaults: tuple[Workspace, ...], at: datetime
    ) -> None:
        """Seed the three defaults and existing members once as a single operation."""

    async def add_new_bots(
        self, ctx: TenantContext, key: str, bot_ids: tuple[UUID, ...], at: datetime
    ) -> None:
        """Append bots created in this bootstrap only, preserving user adjustments."""

    async def create(
        self, ctx: TenantContext, item: Workspace, at: datetime, *, work: UnitOfWork | None = None
    ) -> Workspace: ...

    async def update(self, ctx: TenantContext, item: Workspace, at: datetime) -> Workspace:
        """Update metadata only when the stored version matches item.version."""

    async def replace_bots(
        self,
        ctx: TenantContext,
        workspace_id: UUID,
        if_version: int,
        bots: tuple[WorkspaceBot, ...],
        at: datetime,
    ) -> Workspace: ...

    async def delete(self, ctx: TenantContext, workspace_id: UUID, if_version: int) -> None: ...


async def bot_workspace_domains(
    store: WorkspaceStore | None, ctx: TenantContext, bot: Bot
) -> frozenset[str]:
    """Intersect saved membership with the bot's own domain projects.

    Before the first workspace bootstrap a bot's projects are the only membership
    record. A persisted empty set always wins, including after the last removal.
    Never derive a project grant from an assignment, a primary key or the UI.
    """
    if bot.scope_id != bot_scope(ctx.user_id, bot.slug):
        return frozenset()
    root = f"user:{ctx.user_id}/domain:"
    projects = frozenset(
        p.removeprefix(root).partition("/")[0] for p in bot.projects if p.startswith(root)
    )
    if store is None or not projects:
        return projects
    keys = await store.keys_for_bot(ctx, bot.id)
    return projects if keys is None else projects.intersection(keys)
