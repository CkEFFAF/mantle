"""Owner-only Bot configuration preview. Never an execution or approval credential."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from mantle.core.executor import in_placement, to_executor
from mantle.core.permissions import ActionClass, Verdict
from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.substrate.bot_connectors_protocol import ConnectorPreview
from mantle.substrate.bots_protocol import Bot, BotConflict, BotNotFound, BotStore, bot_scope
from mantle.substrate.devices_protocol import DeviceRegistry
from mantle.substrate.duties_protocol import DutyStore
from mantle.substrate.memory_access_log_protocol import AccessFilter, MemoryAccessLog
from mantle.substrate.memory_protocol import MemoryStore
from mantle.substrate.skills_protocol import SkillStore
from mantle.substrate.tasks_protocol import TaskFilter, TaskStore
from mantle.substrate.workspaces_protocol import Workspace, WorkspaceStore

from .memory_defaults import read_roots
from .permissions import ActionRequest, evaluate
from .tools import WORKSPACE_TOOLS, ToolRegistry

type ConnectorLookup = Callable[
    [TenantContext, Bot, list[Workspace], frozenset[UUID]], Awaitable[tuple[ConnectorPreview, ...]]
]
_PREVIEWS: tuple[ActionClass, ...] = (
    "read",
    "web.read",
    "memory.write",
    "record.write",
    "files.write",
    "external.send",
    "device.exec",
    "device.admin",
    "job.launch",
    "job.move",
    "trigger.create",
    "agent.elevate",
    "share.outside_project",
    "spend",
    "delete",
    "device.share",
)


@dataclass(frozen=True, slots=True)
class WorkspaceSummary:
    id: UUID
    title: str
    primary: bool


@dataclass(frozen=True, slots=True)
class ToolSummary:
    name: str
    action_class: str
    source: str


@dataclass(frozen=True, slots=True)
class ToolSwitch:
    name: str
    action_class: str
    enabled: bool


@dataclass(frozen=True, slots=True)
class MountedSkillPreview:
    name: str
    source: str
    pinned: bool


@dataclass(frozen=True, slots=True)
class HostSummary:
    id: UUID
    name: str
    online: bool
    preferred: bool
    allowed: bool


@dataclass(frozen=True, slots=True)
class Execution:
    kind: str
    profile: str | None = None
    agent: str | None = None
    device_id: UUID | None = None
    fallback: str | None = None


@dataclass(frozen=True, slots=True)
class ReadScope:
    workspace_id: UUID | None
    roots: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RecallSummary:
    at: datetime
    decision: str
    hits: int


@dataclass(frozen=True, slots=True)
class MemorySummary:
    private_count: int
    scopes: tuple[ReadScope, ...]
    recent: tuple[RecallSummary, ...]


@dataclass(frozen=True, slots=True)
class TaskSummary:
    created_at: datetime
    status: str


@dataclass(frozen=True, slots=True)
class BotCapabilities:
    bot_id: UUID
    version: int
    status: str
    workspaces: tuple[WorkspaceSummary, ...]
    tools: tuple[ToolSummary, ...]
    switches: tuple[ToolSwitch, ...]
    connectors: tuple[ConnectorPreview, ...] | None
    skills: tuple[MountedSkillPreview, ...]
    executor: Execution
    devices: tuple[HostSummary, ...]
    duties: tuple[str, ...]
    memory: MemorySummary | None
    permissions: dict[str, Verdict]
    automation_count: int | None
    pending: int | None
    running: int | None
    recent_tasks: tuple[TaskSummary, ...]


def _execution(bot: Bot) -> Execution:
    cfg = to_executor(bot.runtime)
    if cfg["kind"] == "native":
        return Execution("native", profile=str(cfg["profile"]))
    return Execution(
        "local_agent",
        agent=str(cfg["agent"]),
        device_id=UUID(str(cfg["device_id"])),
        fallback=str(cfg["fallback"]),
    )


def _read_scopes(
    ctx: TenantContext, bot: Bot, spaces: list[Workspace], now: datetime
) -> tuple[ReadScope, ...]:
    """Use actual workspace defaults and the same subtree checks as a recall preview."""
    personal = f"user:{ctx.user_id}"
    result = []
    targets: tuple[Workspace | None, ...] = tuple(spaces) or (None,)
    for space in targets:
        roots = read_roots(ctx, bot, space.settings if space else {})
        if roots is None:
            roots = (bot.scope_id, *bot.projects)
        visible = []
        for root in dict.fromkeys((personal, *roots)):
            if root != personal and not root.startswith(personal + "/"):
                continue
            action = ActionRequest(
                bot.id, None, "read", root, read_roots=((root, root != personal),)
            )
            if evaluate(bot, action, now).result == "allow":
                visible.append(root)
        result.append(ReadScope(space.id if space else None, tuple(visible)))
    return tuple(result)


@dataclass(frozen=True, slots=True)
class CapabilityService:
    bots: BotStore
    workspaces: WorkspaceStore
    tools: ToolRegistry
    skills: SkillStore
    duties: DutyStore
    devices: DeviceRegistry
    tasks: TaskStore
    access: MemoryAccessLog
    memory: MemoryStore | None
    connectors: ConnectorLookup | None
    clock: Clock
    heartbeat: timedelta
    policy_enabled: bool

    async def _hosts(
        self, ctx: TenantContext, bot: Bot, executor: Execution, now: datetime
    ) -> tuple[HostSummary, ...]:
        result = []
        for key in dict.fromkeys((bot.home_device, *bot.allowed_devices, executor.device_id)):
            if key is None:
                continue
            device = await self.devices.get(ctx, key)
            if (
                not device
                or device.id != key
                or device.owner_id != ctx.user_id
                or device.revoked_at
            ):
                continue
            online = (
                device.status == "online"
                and device.last_seen_at is not None
                and now < device.last_seen_at + self.heartbeat * 3
            )
            result.append(
                HostSummary(
                    key,
                    device.name,
                    online,
                    key == bot.home_device,
                    in_placement(key, bot.home_device, bot.allowed_devices),
                )
            )
        return tuple(result)

    async def _memory(
        self, ctx: TenantContext, bot: Bot, spaces: list[Workspace], now: datetime
    ) -> MemorySummary | None:
        if self.memory is None:
            return None
        recent = await self.access.page(ctx, AccessFilter(actor=bot.id, op="recall"), limit=3)
        return MemorySummary(
            await self.memory.active_count(ctx, bot.scope_id, now),
            _read_scopes(ctx, bot, spaces, now) if self.policy_enabled else (),
            tuple(
                RecallSummary(row.at, row.decision, len(row.memory_ids))
                for row in recent
                if row.actor.kind == "bot"
                and row.actor.id == bot.id
                and row.actor.belongs_to(ctx.user_id)
                and row.op == "recall"
            ),
        )

    async def preview(self, ctx: TenantContext, bot_id: UUID) -> BotCapabilities:
        bot = await self.bots.get(ctx, bot_id)
        if bot is None or bot.id != bot_id or bot.scope_id != bot_scope(ctx.user_id, bot.slug):
            raise BotNotFound
        now = self.clock.now()
        executor = _execution(bot)
        spaces = [
            w
            for w in await self.workspaces.list_workspaces(ctx)
            if w.scope_id == f"user:{ctx.user_id}/domain:{w.key}"
            and any(member.bot_id == bot.id for member in w.bots)
        ]
        members = [(w, member) for w in spaces for member in w.bots if member.bot_id == bot_id]
        # Workspace rows repeat the same Bot totals. Do not sum across memberships.
        counters = members[0][1] if members else None
        skills = await self.skills.resolved(ctx, bot.id)
        duties = await self.duties.assignments(ctx)
        tasks = await self.tasks.list_tasks(ctx, TaskFilter(bot_id=bot.id), limit=3)
        tools = await self.tools.available_for(ctx, bot)
        devices = await self._hosts(ctx, bot, executor, now)
        connectors = None
        if self.connectors is not None and self.policy_enabled:
            allowed = frozenset(d.id for d in devices if d.allowed)
            connectors = (
                await self.connectors(ctx, bot, spaces, allowed)
                if executor.kind == "native" or executor.device_id in allowed
                else ()
            )
        report = BotCapabilities(
            bot_id=bot.id,
            version=bot.version,
            status=bot.status,
            workspaces=tuple(WorkspaceSummary(w.id, w.title, m.primary) for w, m in members),
            tools=tuple(
                ToolSummary(
                    tool.name,
                    tool.action_class,
                    "explicit"
                    if tool.name in bot.tools
                    else "workspace"
                    if tool.name in WORKSPACE_TOOLS
                    else "default",
                )
                for tool in tools
            ),
            switches=tuple(
                ToolSwitch(tool.name, tool.action_class, any(t.name == tool.name for t in tools))
                for tool in self.tools.switchable()
            ),
            connectors=connectors,
            skills=tuple(
                MountedSkillPreview(s.skill.name, s.skill.source, s.pinned) for s in skills
            ),
            devices=devices,
            executor=executor,
            duties=tuple(sorted(d for d, assigned in duties.items() if assigned == bot.id)),
            memory=await self._memory(ctx, bot, spaces, now),
            permissions={
                c: evaluate(bot, ActionRequest(bot.id, None, c, bot.scope_id), now).result
                for c in _PREVIEWS
                if self.policy_enabled
            },
            automation_count=counters.automations if counters else None,
            pending=counters.pending if counters else None,
            running=counters.running if counters else None,
            recent_tasks=tuple(
                TaskSummary(t.created_at, t.status) for t in tasks if t.bot_id == bot.id
            ),
        )
        check = await self.bots.get(ctx, bot.id)
        if check is None or check.id != bot.id or check.scope_id != bot.scope_id:
            raise BotNotFound
        if check.version != bot.version or check.status != bot.status:
            raise BotConflict(check.version)
        return report
