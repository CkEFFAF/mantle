"""Tools a native bot can call, their argument checks and the registry (m03 §3)."""

import math
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import RefId, TrustLevel
from mantle.substrate.bots_protocol import Bot, bot_scope
from mantle.substrate.context_protocol import RecallSelection
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.tasks_protocol import Run, Task
from mantle.substrate.workspaces_protocol import WorkspaceStore, bot_workspace_domains

from .model import ToolDef
from .research_policy import (
    RESEARCH_READS,
    from_own_device,
    is_research_tool,
    offered_research_tools,
    research_category,
    research_project,
)
from .shared_memory_policy import PROPOSE_SHARED, proposal_target

type ActionClass = Literal[
    "read",
    "record.write",
    "memory.write",
    "task.write",
    "ask",
    "files.read",
    "files.write",
    "device.exec",
    "agent",
    "network",
    "job.launch",
    "job.move",
]
# Until the permission engine (M5) decides each call, native bots only get these classes.
# Device classes are offered because every device call passes a folder grant or an approval.
ALLOWED_CLASSES: frozenset[str] = frozenset(
    {
        "read",
        "record.write",
        "memory.write",
        "task.write",
        "ask",
        "files.read",
        "files.write",
        "device.exec",
        "agent",
    }
)
HANDOFF = "bots.handoff"
HANDOFF_READ = "handoff.read"
DEVICE_NOTES = "device.notes"
DEVICE_NOTE = "device.note"
DEVICE_JOB = "device.job"
DEVICE_SDK = "device.sdk"
NOTE_DELIVERY = "agent.note"
"""What an approved call returned, sealed with the approval of the launch that delivers it."""
SWITCHED_OFF = "-"
"""``-name`` in a bot's tools takes away a tool it would have by default."""


def switched_off(bot: Bot, name: str) -> bool:
    return SWITCHED_OFF + name in bot.tools


ALWAYS_AVAILABLE = frozenset(
    {
        HANDOFF,
        HANDOFF_READ,
        "ask_user",
        "tasks.update",
        "devices.list",
        "device.ls",
        "device.read",
        "device.write",
        "device.run",
        "device.agent",
        "device.copy",
        DEVICE_NOTES,
        DEVICE_NOTE,
        DEVICE_JOB,
        DEVICE_SDK,
        "experiments.list",
        "experiments.get",
        "bots.list",
        "bots.create",
        "bots.update",
        "chats.list",
        "chats.create",
        "chats.update",
    }
)
WORKSPACE_TOOLS = frozenset(
    {
        "daily.capture",
        "daily.collection.query",
        "daily.calendar.list",
        "daily.todos.list",
        "daily.inbox.list",
        "learning.graph",
        "learning.suggest",
        "learning.chapter",
        "learning.section.write",
        "learning.question.write",
        "learning.edit.suggest",
        "learning.visual.write",
        "learning.explain_from_known",
        "paper.search",
        "paper.read",
        "paper.key_points",
        "paper.mark",
        "paper.translate",
    }
)
"""Defaults for members of the corresponding domain. Membership never grants access to
a project. Explicit tool grants still go through the normal permission engine."""
EXPERIMENT_ANALYSIS = frozenset({"experiments.compare", "experiments.best", "experiments.curve"})
"""Offered to bots with the experiments panel (or that list them), so other bots' prompts
do not pay for their schemas."""


def tool_domain(name: str) -> str:
    """The workspace a default tool belongs to. Papers live in the research workspace."""
    head = name.partition(".")[0]
    return "research" if head == "paper" else head


class ToolError(Exception):
    """A failure whose message is safe to show the model."""

    def __init__(
        self, message: str, *, trust: TrustLevel = "internal", references: tuple[RefId, ...] = ()
    ) -> None:
        super().__init__(message)
        self.trust = trust
        self.references = references


@dataclass(frozen=True, slots=True)
class ToolResult:
    content: str
    ok: bool = True
    trust: TrustLevel = "internal"
    question: str | None = None
    """Set by ``ask_user`` and approvals: the run waits for an answer."""
    options: tuple[str, ...] = ()
    """Answers to pick from, for ``ask_user``. ``question`` lists them too, for plain text."""
    wait_on: Literal["user", "approval"] = "user"
    approval_id: UUID | None = None
    references: tuple[RefId, ...] = ()
    recall: RecallSelection | None = None
    external_sources: tuple[RefId, ...] = ()
    pending_connector: str | None = None
    files: tuple[JsonObject, ...] = ()
    """What the tool changed on a device, shown with the bot's reply."""
    note: str | None = None
    """The outcome of a resumed agent call. It goes into the next prompt and is never saved."""

    def isolation_sources(self) -> tuple[RefId, ...]:
        extra = (
            tuple(source for item in self.recall.pieces for source in item.external_sources)
            if self.recall
            else ()
        )
        return (*self.references, *self.external_sources, *extra)


@dataclass(frozen=True, slots=True)
class ToolContext:
    tenant: TenantContext
    bot: Bot
    task: Task
    run: Run
    trust: TrustLevel = "internal"
    work: UnitOfWork | None = field(default=None, repr=False)
    tainted_by: tuple[RefId, ...] = ()
    invocation: JsonObject | None = field(default=None, repr=False)
    check_run: Callable[[], Awaitable[None]] | None = field(default=None, repr=False)

    # Pinned by the server before permission checks. Model arguments cannot populate these.
    memory_roots: tuple[str, ...] | None = field(default=None, repr=False)
    memory_target: str | None = field(default=None, repr=False)

    # Set by the native dispatcher only after the permission gate returned no pending action.
    permission_checked: bool = field(default=False, repr=False)

    def readable(self, scope_id: str) -> bool:
        """The bot's knowledge boundary: its own scope, its projects and the user root."""
        if scope_id == f"user:{self.tenant.user_id}":
            return True
        roots = (self.bot.scope_id, *self.bot.projects)
        return any(scope_id == root or scope_id.startswith(root + "/") for root in roots)

    def writable(self, scope_id: str) -> bool:
        return scope_id != f"user:{self.tenant.user_id}" and self.readable(scope_id)


type Handler = Callable[[ToolContext, Mapping[str, JsonValue]], Awaitable[ToolResult]]


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, JsonValue]
    action_class: ActionClass
    handler: Handler = field(repr=False)
    timeout_s: float = 60.0
    verbatim: bool = False
    """The result is the owner's own bots' writing: marked external where it is, never condensed."""
    resolves_device: bool = False
    prepare_context: (
        Callable[[ToolContext, Mapping[str, JsonValue]], Awaitable[ToolContext]] | None
    ) = field(default=None, repr=False)

    async def prepare(self, context: ToolContext, args: Mapping[str, JsonValue]) -> ToolContext:
        return await self.prepare_context(context, args) if self.prepare_context else context

    def definition(self) -> ToolDef:
        return ToolDef(self.name, self.description, self.parameters)


def _type_ok(kind: object, value: object) -> bool:
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    if kind == "string":
        return isinstance(value, str)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(float(value))
        )
    if kind == "null":
        return value is None
    return True


def check_arguments(schema: Mapping[str, JsonValue], value: object, path: str = "") -> str | None:
    """A small JSON Schema subset: type, required, properties, additionalProperties,
    enum, minLength, maxLength, minimum, maximum, maxItems and items."""
    where = path or "arguments"
    kind = schema.get("type")
    if kind is not None and not _type_ok(kind, value):
        return f"{where} must be {kind}"
    enum = schema.get("enum")
    if isinstance(enum, list) and value not in enum:
        return f"{where} must be one of {enum}"
    if isinstance(value, str):
        low, high = schema.get("minLength"), schema.get("maxLength")
        if isinstance(low, int) and len(value) < low:
            return f"{where} is too short"
        if isinstance(high, int) and len(value) > high:
            return f"{where} is too long: at most {high} characters"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        low, high = schema.get("minimum"), schema.get("maximum")
        if isinstance(low, (int, float)) and value < low:
            return f"{where} is below {low}"
        if isinstance(high, (int, float)) and value > high:
            return f"{where} is above {high}"
    if isinstance(value, list):
        most = schema.get("maxItems")
        if isinstance(most, int) and len(value) > most:
            return f"{where} has too many items"
        items = schema.get("items")
        if isinstance(items, dict):
            for index, item in enumerate(value):
                if problem := check_arguments(items, item, f"{where}[{index}]"):
                    return problem
    if isinstance(value, dict):
        properties = schema.get("properties")
        properties = properties if isinstance(properties, dict) else {}
        required = schema.get("required")
        for name in required if isinstance(required, list) else []:
            if name not in value:
                return f"{where}.{name} is required"
        if schema.get("additionalProperties") is False:
            extra = sorted(set(value) - set(properties))
            if extra:
                return f"{where} has unknown field {extra[0]}"
        for name, item in value.items():
            sub = properties.get(name)
            if isinstance(sub, dict) and (problem := check_arguments(sub, item, f"{where}.{name}")):
                return problem
    return None


class ToolRegistry:
    def __init__(
        self, tools: list[Tool] | None = None, *, workspaces: WorkspaceStore | None = None
    ) -> None:
        self._workspaces = workspaces
        self._tools: dict[str, Tool] = {}
        self._has_research = False
        for tool in tools or []:
            self.register(tool)

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError("A tool with this name is already registered")
        self._tools[tool.name] = tool
        if is_research_tool(tool.name):
            self._has_research = True

    def switchable(self) -> list[Tool]:
        """What an owner may give a bot or take away one by one. Research writes have their own
        confirmation surface, and shared-memory proposals their own setting."""
        return [
            tool
            for name, tool in sorted(self._tools.items())
            if tool.action_class in ALLOWED_CLASSES
            and not is_research_tool(name)
            and name != PROPOSE_SHARED
        ]

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    async def available_for(
        self,
        ctx: TenantContext,
        bot: Bot,
        *,
        context: ToolContext | None = None,
        now: datetime | None = None,
        permissions: bool = False,
    ) -> list[Tool]:
        """Resolve defaults from the tenant's current memberships for each run and preview."""
        if bot.scope_id != bot_scope(ctx.user_id, bot.slug) or (
            context is not None and context.tenant.user_id != ctx.user_id
        ):
            return []
        domains = await bot_workspace_domains(self._workspaces, ctx, bot)
        return self.for_bot(bot, context=context, now=now, permissions=permissions, domains=domains)

    async def has_domain(self, ctx: TenantContext, bot: Bot, domain: str) -> bool:
        return domain in await bot_workspace_domains(self._workspaces, ctx, bot)

    async def verify_default(self, ctx: TenantContext, bot: Bot, name: str) -> None:
        """A membership can be removed while the model is generating an invocation."""
        if name in bot.tools or (name not in WORKSPACE_TOOLS and name not in RESEARCH_READS):
            return
        if not await self.has_domain(ctx, bot, tool_domain(name)):
            raise ToolError("The workspace tool is no longer available.")

    def for_bot(
        self,
        bot: Bot,
        *,
        context: ToolContext | None = None,
        now: datetime | None = None,
        permissions: bool = False,
        domains: frozenset[str] | None = None,
    ) -> list[Tool]:
        """Static tool selection after resolving membership. Fail closed without a lookup."""
        if domains is None:
            # Only standalone (non-persistent) registries support the legacy sync interface.
            domains = (
                frozenset({"daily", "learning", "research"})
                if self._workspaces is None and any("/domain:" in p for p in bot.projects)
                else frozenset()
            )
        wanted = set(bot.tools) | ALWAYS_AVAILABLE
        if PROPOSE_SHARED in wanted and (
            not permissions
            or context is None
            or context.bot != bot
            or proposal_target(context) is None
        ):
            wanted.remove(PROPOSE_SHARED)
        if context is not None and context.task.conversation_id is None:
            wanted -= {HANDOFF, HANDOFF_READ}
        if "experiments" in bot.sidebar:
            wanted |= EXPERIMENT_ANALYSIS
        wanted.update(name for name in WORKSPACE_TOOLS if tool_domain(name) in domains)
        wanted.difference_update([name for name in wanted if switched_off(bot, name)])
        research = set[str]()
        if (
            self._has_research
            and context
            and now is not None
            and context.bot == bot
            and context.task.bot_id == bot.id
            and context.run.bot_id == bot.id
            and context.run.task_id == context.task.id
            and context.run.status == "running"
        ):
            project = research_project(
                bot,
                context.task.scope_id,
                context.tenant.user_id,
                acp=from_own_device(bot, context.trust, context.tainted_by),
            )
            research = offered_research_tools(bot, project, now, permissions=permissions)
            if "research" not in domains:
                research.intersection_update(bot.tools)
        return [
            tool
            for name, tool in sorted(self._tools.items())
            if (
                name in research and tool.action_class == research_category(name)
                if is_research_tool(name)
                else name in wanted and tool.action_class in ALLOWED_CLASSES
            )
        ]
