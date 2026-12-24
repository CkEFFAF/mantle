"""Role templates and personal bots (m08 §2, M2-13)."""

import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core import context
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .events_protocol import EventActor, EventDraft
from .protocol import Owner, UnitOfWork
from .skills_protocol import SkillBinding

type BotStatus = Literal["active", "paused", "degraded"]
type NightPolicy = Literal["quiet", "normal", "urgent_only"]
BOT_SLUG = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?")
TEMPLATE_ID = re.compile(r"[a-z][a-z0-9-]{0,31}")
COLOR = re.compile(r"#[0-9a-f]{6}")


class BotNotFound(LookupError):
    """The bot does not exist or belongs to someone else."""


class BotConflict(ValueError):
    def __init__(self, current: int | None = None, *, reason: str = "version") -> None:
        super().__init__("Bot conflict")
        self.current = current
        self.reason = reason


def with_style(bot: "Bot", instructions: str) -> str:
    style = bot.style.strip()
    return f"{instructions}\n\nHow to talk to the user: {style}".strip() if style else instructions


class TemplateNotFound(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class RoleTemplate:
    id: str
    version: int
    name: str
    instructions: str
    sidebar: list[str]
    tools: list[str]
    publishes: list[str]
    default_permission_mode: JsonObject
    default_capabilities: list[str]
    model_profiles: JsonObject

    @property
    def role(self) -> str:
        return f"{self.id}@{self.version}"


@dataclass(frozen=True, slots=True)
class Bot:
    id: UUID
    slug: str
    name: str
    avatar_color: str
    role: str
    instructions: str
    scope_id: str
    projects: list[str]
    publishes: list[str]
    sidebar: list[str]
    permission_mode: JsonObject
    notify: JsonObject
    model_profiles: JsonObject
    tools: list[str]
    max_concurrent_runs: int
    night_policy: NightPolicy
    status: BotStatus
    version: int
    created_at: datetime
    updated_at: datetime
    home_device: UUID | None = None
    allowed_devices: list[UUID] = field(default_factory=list)
    runtime: JsonObject = field(default_factory=lambda: {"kind": "native"})
    """``{"kind": "native"}`` or ``{"kind": "acp", "device_id", "agent", "cwd"}``."""
    skills: tuple[SkillBinding, ...] = ()
    style: str = ""
    """How the bot talks. Kept apart from what it does, so either can change alone."""


@dataclass(frozen=True, slots=True)
class BotDraft:
    id: UUID
    slug: str
    name: str
    avatar_color: str
    template: RoleTemplate
    instructions: str = ""
    projects: tuple[str, ...] = ()
    model_profiles: JsonObject = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class BotChanges:
    name: str | None = None
    avatar_color: str | None = None
    instructions: str | None = None
    projects: tuple[str, ...] | None = None
    model_profiles: JsonObject | None = None
    permission_mode: JsonObject | None = None
    notify: JsonObject | None = None
    max_concurrent_runs: int | None = None
    night_policy: NightPolicy | None = None
    home_device: UUID | None = None
    allowed_devices: tuple[UUID, ...] | None = None
    status: BotStatus | None = None
    runtime: JsonObject | None = None
    skills: tuple[SkillBinding, ...] | None = None
    tools: tuple[str, ...] | None = None
    style: str | None = None


def apply_changes(current: Bot, changes: BotChanges) -> Bot:
    """The bot after ``changes``; ``None`` fields keep the current value."""
    return replace(
        current,
        name=current.name if changes.name is None else changes.name,
        avatar_color=current.avatar_color if changes.avatar_color is None else changes.avatar_color,
        instructions=current.instructions if changes.instructions is None else changes.instructions,
        style=current.style if changes.style is None else changes.style,
        model_profiles=current.model_profiles
        if changes.model_profiles is None
        else changes.model_profiles,
        permission_mode=current.permission_mode
        if changes.permission_mode is None
        else changes.permission_mode,
        notify=current.notify if changes.notify is None else changes.notify,
        max_concurrent_runs=current.max_concurrent_runs
        if changes.max_concurrent_runs is None
        else changes.max_concurrent_runs,
        night_policy=current.night_policy if changes.night_policy is None else changes.night_policy,
        home_device=current.home_device if changes.home_device is None else changes.home_device,
        status=current.status if changes.status is None else changes.status,
        projects=current.projects if changes.projects is None else list(changes.projects),
        allowed_devices=current.allowed_devices
        if changes.allowed_devices is None
        else list(changes.allowed_devices),
        tools=current.tools if changes.tools is None else list(changes.tools),
        skills=current.skills if changes.skills is None else changes.skills,
        runtime=current.runtime if changes.runtime is None else dict(changes.runtime),
    )


def bot_scope(user_id: UUID, slug: str) -> str:
    return f"user:{user_id}/agent:{slug}"


def bot_event(ctx: TenantContext, bot_id: UUID, event_type: str) -> EventDraft:
    request_id = context.request_id.get()
    return EventDraft(
        Owner.user(ctx.user_id),
        EventActor("user", ctx.user_id, "session"),
        event_type,
        {"user_id": str(ctx.user_id), "bot_id": str(bot_id)},
        request_id=UUID(request_id) if request_id else None,
    )


class TemplateStore(Protocol):
    async def templates(self) -> list[RoleTemplate]:
        """The newest version of every template."""
        ...

    async def template(
        self, template_id: str, version: int | None = None, *, work: UnitOfWork | None = None
    ) -> RoleTemplate:
        """A template version, or the newest one; raises ``TemplateNotFound``."""
        ...


def trust_mode(mode: JsonObject, on: bool) -> JsonObject:
    if (mode.get("preset") == "full_trust") == on:
        return mode
    return {"preset": "full_trust" if on else "ask_for_risky", "rules": mode.get("rules") or []}


MAX_RULES = 100
"""As ``core.permissions.Policy`` allows."""


def admin_mode(mode: JsonObject, device_id: UUID) -> JsonObject:
    """``mode`` with administrator rights on one device allowed from now on."""
    raw = mode.get("rules")
    rules = [
        rule
        for rule in (raw if isinstance(raw, list) else [])
        if not isinstance(rule, dict)
        or rule.get("class") != "device.admin"
        or rule.get("device") != str(device_id)
        or rule.get("scope") is not None
    ]
    if len(rules) >= MAX_RULES:
        return mode
    allowed: JsonObject = {
        "class": "device.admin",
        "device": str(device_id),
        "decision": "allow",
    }
    return {**mode, "preset": mode.get("preset") or "ask_for_risky", "rules": [*rules, allowed]}


class BotStore(Protocol):
    async def create(
        self, ctx: TenantContext, draft: BotDraft, now: datetime, *, work: UnitOfWork | None = None
    ) -> Bot:
        """Create the bot and its private scope; a used slug raises ``BotConflict('slug')``."""
        ...

    async def list_bots(self, ctx: TenantContext) -> list[Bot]: ...

    async def get(
        self, ctx: TenantContext, bot_id: UUID, *, work: UnitOfWork | None = None
    ) -> Bot | None: ...

    async def update(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        changes: BotChanges,
        expected_version: int | None,
        now: datetime,
        *,
        clear_home: bool = False,
    ) -> Bot:
        """Apply changes; ``expected_version`` None skips the check (pause and resume)."""
        ...

    async def set_full_trust(
        self, ctx: TenantContext, bot_id: UUID, on: bool, now: datetime
    ) -> Bot:
        """Switch between "ask about risky actions" and "never ask", keeping the owner's rules.

        The version stays: every decision reads the live mode, so work in progress goes on under
        the new mode instead of stopping because its bot changed.
        """
        ...

    async def allow_admin(
        self, ctx: TenantContext, bot_id: UUID, device_id: UUID, now: datetime
    ) -> Bot:
        """Keep "always allow" for administrator rights on a device. The version stays, as above."""
        ...
