"""Mantle tools for local coding agents (M3-07).

A Claude, Codex or Gemini session run by a local agent bot (F-02) reaches these tools through
an MCP server the device client starts for that session. Calls travel over the device's
authenticated link as ``call`` frames tied to the running invoke, so the agent never holds a
credential. A call is served only while that run is running on that device for that bot, and
agent claims remain untrusted. A direct user request can be saved from the original message.
"""

import asyncio
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import partial
from typing import Any
from uuid import UUID

from pydantic import JsonValue

from mantle.core.executor import legacy_agent, may_launch
from mantle.core.permissions import Policy
from mantle.core.protocol import Clock, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel, external_text
from mantle.substrate.bots_protocol import Bot, BotStore
from mantle.substrate.conversations_protocol import ConversationStore
from mantle.substrate.device_access_protocol import (
    DeviceAccessStore,
    normal_path,
    operation_fingerprint,
)
from mantle.substrate.tasks_protocol import Run, Task, TaskStore, owns_run_lease

from .agent import ReadExternal, RunEvent
from .agent_connectors import UNAVAILABLE, WIRE_PREFIX, AgentConnectors
from .agent_questions import AgentQuestions, Channel
from .connector_permissions import AgentConnectorCatalog, NativeConnector, resumed_approval
from .long_results import AGENT_MORE, pageable
from .permissions import ActionRequest, evaluate
from .progress import REMINDER, reminder_due
from .protocol import DeviceBridge
from .research_policy import RESEARCH_READS, research_granted, research_project
from .skill_tools import SkillRuntime, SkillSession
from .supervisor import RunTransaction
from .tool_permissions import ToolPermissions
from .tools import (
    ALWAYS_AVAILABLE,
    DEVICE_SDK,
    EXPERIMENT_ANALYSIS,
    HANDOFF,
    NOTE_DELIVERY,
    WORKSPACE_TOOLS,
    Tool,
    ToolContext,
    ToolError,
    ToolRegistry,
    ToolResult,
    check_arguments,
    switched_off,
    tool_domain,
)

AGENT_TOOLS = (
    "memory.recall",
    "memory.remember",
    "records.query",
    "experiments.list",
    "experiments.get",
    "experiments.compare",
    "experiments.best",
    "experiments.curve",
)
_EXTRA = {
    "records.put": "records.put",
    "tasks.update": "tasks.update",
    "ask_user": "ask_user",
    "files.share": "device.copy",
    "devices.list": "devices.list",
    "device.ls": "device.ls",
    "device.read": "device.read",
    HANDOFF: HANDOFF,
}
_LOOKS = frozenset({"devices.list", "device.ls", "device.read"})
_OWN_DEVICE = frozenset({"device.ls", "device.read", "device.write", "device.run"})
AGENT_RUN_S = 420
"""How long a command may take while the agent waits. The device drops a call after 600 s."""
MAX_NOTE = 32_000
APPROVAL_WAIT_S = 100.0
"""How long an agent's turn holds on for the owner. With the longest command it stays below the
600 s after which the device drops the call; a later answer resumes the task as before."""
APPROVAL_POLL_S = 1.0
DENIED = "The owner did not allow this. Do not try it again; find another way or ask them."
MAX_CONTENT = 65_536
# The device RPC and stdio socket time out at 600s. Leave time to abort staged writes.
SHARE_TIMEOUT_S = 480.0
PERMISSION_TOOL = "agent.permission"
"""The device asks how the owner answered its agent's permission request (M6-01)."""
PERMISSION_WAIT_S = 20.0
PERMISSION_POLL_S = 0.5
_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_REMEMBER = re.compile(
    r"^(?:(?:请|帮我)?记住|(?:please\s+)?remember\b(?:\s+that\b)?)[\s,，:：]*",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class CallOutcome:
    ok: bool
    content: str = ""
    error: str | None = None


def refused(message: str) -> CallOutcome:
    return CallOutcome(False, error=message)


def _safe_share(args: Mapping[str, JsonValue], device: UUID) -> bool:
    if args.get("from_device") != str(device) or args.get("overwrite") is True:
        return False
    dest = args.get("to_device")
    try:
        return isinstance(dest, str) and str(UUID(dest)) == dest and dest != str(device)
    except ValueError:
        return False


def _elsewhere(args: Mapping[str, JsonValue], device: UUID) -> bool:
    """An agent started on its own device would share this run's tools and could start more."""
    target = args.get("device")
    try:
        return isinstance(target, str) and str(UUID(target)) == target and target != str(device)
    except ValueError:
        return False


def _for_agent(tool: Tool) -> Tool:
    """The native tool, with the limits and hints that hold while an agent waits on a device."""
    about, schema = tool.description, tool.parameters
    if tool.name in _OWN_DEVICE:
        about += " Another of the owner's devices; on the device you run on, use your own tools."
    if tool.name == "device.run":
        about += (
            f" At most {AGENT_RUN_S} seconds, during which nothing else you do gets through: give "
            "longer work background=true. That also works on the device you run on, and unlike "
            "your own background shells it wakes you after your turn has ended."
        )
        props = schema.get("properties")
        if isinstance(props, dict):
            limit: JsonValue = {"type": "number", "minimum": 1, "maximum": AGENT_RUN_S}
            schema = {**schema, "properties": {**props, "timeout_s": limit}}
    if tool.name == "device.agent":
        about += " Use the canonical id of another device; that agent cannot start further ones."
    return replace(tool, description=about, parameters=schema)


def _legacy_device(bot: Bot) -> bool:
    return legacy_agent(bot.runtime, bot.home_device, bot.allowed_devices)


def _active(
    bot: Bot, task: Task, run: Run, device: UUID, clock: Clock, *, preparing: bool = False
) -> bool:
    return (
        bot.status == "active"
        and may_launch(bot.runtime, device, bot.home_device, bot.allowed_devices)
        and run.bot_id == task.bot_id == bot.id
        and run.task_id == task.id
        and run.device_id in (None, device)
        and "executor_fallback" not in run.checkpoint
        and task.status == "running"
        and owns_run_lease(run, run, clock.now())
        and run.checkpoint.get("acp_active_version", bot.version) == bot.version
        and (
            _legacy_device(bot)
            or (
                (preparing or run.checkpoint.get("acp_active_version") == bot.version)
                and run.lease_expires_at is not None
            )
        )
    )


# 0027 templates use legacy capability aliases (records.search etc.). They do
# not grant any of these reads. Never expose a registry entry by class alone.
_READ_TOOLS = (
    "records.get",
    "refs.open",
    "learning.graph",
    "learning.chapter",
    "learning.explain_from_known",
    "daily.calendar.list",
    "daily.todos.list",
    "daily.inbox.list",
    "daily.collection.query",
)


@dataclass(frozen=True, slots=True)
class AgentReads:
    context: ToolContext
    device: UUID
    tools: dict[str, Tool]
    skills: SkillSession | None

    @property
    def key(self) -> tuple[UUID, UUID, int, UUID]:
        run = self.context.run
        return (self.context.tenant.user_id, run.id, run.lease_epoch, self.device)

    async def verify(self) -> None:
        if self.skills:
            await self.skills.verify()


def _read_allowed(context: ToolContext, device: UUID, clock: Clock) -> bool:
    bot = context.bot
    scope = context.task.scope_id or bot.scope_id
    if (
        _legacy_device(bot)
        or not _active(bot, context.task, context.run, device, clock, preparing=True)
        or not context.readable(scope)
        or context.trust != "untrusted"
        or f"device:{device}" not in context.tainted_by
    ):
        return False
    # A device-scoped denial may be narrower than the task (e.g. a
    # particular attachment). Do not issue a broad device read in that case.
    try:
        policy = Policy.model_validate(bot.permission_mode)
    except ValueError:
        return False
    if any(
        rule.action_class == "read"
        and rule.device == device
        and (rule.decision != "allow" or rule.limit)
        for rule in policy.rules
    ):
        return False
    return all(
        evaluate(
            bot, ActionRequest(bot.id, context.run.id, "read", scope, target), clock.now()
        ).result
        == "allow"
        for target in (None, device)
    )


def _in_domain(call: ToolContext, name: str, clock: Clock) -> bool:
    domain = name.partition(".")[0]
    if domain not in {"learning", "daily"}:
        return True
    # These services read an owner-wide collection, not just one project.
    root = f"user:{call.tenant.user_id}"
    area = f"{root}/domain:{domain}"
    scope = call.task.scope_id or call.bot.scope_id
    return (scope == area or scope.startswith(area + "/")) and evaluate(
        call.bot,
        ActionRequest(
            call.bot.id, call.run.id, "read", scope, read_roots=((root, False), (area, True))
        ),
        clock.now(),
    ).result == "allow"


# Served by the pinned read route, which is stricter about where the data may go.
_PINNED = frozenset(_READ_TOOLS) | RESEARCH_READS
_LISTED = (frozenset(AGENT_TOOLS) | frozenset(_EXTRA)) - {"files.share"}


class AgentToolCalls:
    def __init__(
        self,
        registry: ToolRegistry,
        tasks: TaskStore,
        bots: BotStore,
        clock: Clock,
        transaction: RunTransaction,
        conversations: ConversationStore | None = None,
        permissions: ToolPermissions | None = None,
        read_external: ReadExternal | None = None,
        *,
        access: DeviceAccessStore | None = None,
        questions: AgentQuestions | None = None,
        skills: SkillRuntime | None = None,
        connectors: AgentConnectorCatalog | None = None,
        approval_wait_s: float = 0.0,
    ) -> None:
        self._approval_wait = approval_wait_s
        self._connectors = connectors
        self._skills = skills
        self._active_reads: dict[tuple[UUID, UUID, int, UUID], AgentReads] = {}
        self.questions = questions
        self._access = access
        self._registry = registry
        self._tasks = tasks
        self._bots = bots
        self._clock = clock
        self._transaction = transaction
        self._conversations = conversations
        self._permissions = permissions
        self._read_external = read_external

    async def _connector_session(
        self,
        ctx: TenantContext,
        device: UUID,
        lease: Run,
        channel: Channel | None,
        standing: bool,
        bridge: DeviceBridge,
    ) -> AgentConnectors:
        if not (
            self._connectors
            and self._permissions
            and self._read_external
            and self.questions
            and self._access
        ):
            raise ToolError(UNAVAILABLE)
        run = await self._tasks.get_run(ctx, lease.id)
        bot = await self._bots.get(ctx, lease.bot_id)
        task = await self._tasks.get(ctx, lease.task_id)
        if (
            not bot
            or not task
            or not run
            or _legacy_device(bot)
            or task.has_device_job
            or not _active(bot, task, run, device, self._clock)
            or not owns_run_lease(run, lease, self._clock.now())
            or "in_flight_tool" in run.checkpoint
        ):
            raise ToolError(UNAVAILABLE)
        call = ToolContext(ctx, bot, task, run, "untrusted", tainted_by=(f"device:{device}",))
        access, questions = self._access, self.questions
        cwd = normal_path(str(bot.runtime["cwd"]))

        async def check() -> None:
            if not any(
                view.id == device and view.online and {"call.v1", "acp"} <= view.features
                for view in await bridge.devices(ctx)
            ):
                raise ToolError(UNAVAILABLE)
            if standing and not await access.use(ctx, device, "agent", cwd, bot.id, consume=False):
                raise ToolError(UNAVAILABLE)
            current_bot = await self._bots.get(ctx, bot.id)
            current_task = await self._tasks.get(ctx, task.id)
            current = await self._tasks.get_run(ctx, run.id)
            if (
                current_bot != bot
                or not current_task
                or current_task.version != task.version
                or current_task.scope_id != task.scope_id
                or not current
                or not owns_run_lease(current, run, self._clock.now())
                or not _active(bot, current_task, current, device, self._clock)
                or questions.active(ctx, current) is not channel
            ):
                raise ToolError(UNAVAILABLE)

        return await AgentConnectors.open(
            call, device, self._connectors, self._tasks, self._clock, self._read_external, check
        )

    async def attach_connectors(
        self, ctx: TenantContext, device: UUID, run: Run, bridge: DeviceBridge, *, standing: bool
    ) -> None:
        if not self._connectors or not self.questions:
            return
        channel = self.questions.active(ctx, run)
        if not channel:
            raise ToolError(UNAVAILABLE)
        channel.connectors = await self._connector_session(
            ctx, device, run, channel, standing, bridge
        )

    async def resume_connector(
        self, ctx: TenantContext, device: UUID, run: Run, bridge: DeviceBridge
    ) -> tuple[ToolResult, NativeConnector]:
        name = run.checkpoint.get("acp_connector")
        if not isinstance(name, str) or not name.startswith(WIRE_PREFIX):
            raise ToolError(UNAVAILABLE)
        session = await self._connector_session(
            ctx, device, run, None, run.checkpoint.get("acp_standing") is not False, bridge
        )
        aid = UUID(str(run.checkpoint["approval_id"]))
        if run.checkpoint.get("acp_delivery") is True:
            if not self._access or name not in session.entries:
                raise ToolError(UNAVAILABLE)
            approved = await self._access.get(ctx, aid)
            if (
                not approved
                or approved.op != "agent.run"
                or approved.device_id != device
                or approved.status != "approved"
                or not approved.review
                or approved.review.expires_at <= self._clock.now()
                or approved.decided_via not in ("ui", "reply")
                or type(epoch := approved.detail.get("lease_epoch")) is not int
                or not resumed_approval(run, approved, epoch)
            ):
                raise ToolError(UNAVAILABLE)
            saved = await self._access.take_invocation(ctx, run, aid, self._clock.now())
            if (
                not saved
                or saved.get("operation") != "connector.delivery"
                or saved.get("alias") != name
                or saved.get("device") != str(device)
                or saved.get("lease_device") != str(run.device_id)
                or saved.get("version") != session.context.bot.version
                or not isinstance(facts := saved.get("facts"), str)
            ):
                raise ToolError(UNAVAILABLE)
            await session.entries[name].verify()
            return ToolResult(facts, trust="untrusted"), session.entries[name]
        result = await session.execute(name, {}, aid)
        return replace(result, content=_render(result.content, "untrusted", name)), session.entries[
            name
        ]

    async def _connector_call(
        self, ctx: TenantContext, run: Run, name: str, args: JsonObject
    ) -> CallOutcome:
        if not self.questions:
            return refused(UNAVAILABLE)
        channel = self.questions.active(ctx, run)
        if (
            not channel
            or channel.busy
            or not channel.connectors
            or name not in channel.connectors.entries
        ):
            return refused(UNAVAILABLE)
        channel.busy = True
        try:
            result = await channel.connectors.execute(name, args)
            if result.question:
                if self.questions.post(ctx, run, result):
                    return CallOutcome(
                        True, "Waiting for the owner in Mantle. This turn is paused."
                    )
                return refused(UNAVAILABLE)
            return CallOutcome(True, _render(result.content, "untrusted", name))
        except Exception:  # noqa: BLE001 - no peer or credential details on the device link.
            self.questions.post(ctx, run, ToolResult("", ok=False, question=UNAVAILABLE))
            return refused(UNAVAILABLE)
        finally:
            channel.busy = False

    async def _reads_offered(self, context: ToolContext, name: str) -> bool:
        """Given to the bot, or a default of a workspace it belongs to, as for a built-in bot."""
        bot = context.bot
        if name in bot.tools:
            return True
        return (
            name in WORKSPACE_TOOLS
            and not switched_off(bot, name)
            and await self._registry.has_domain(context.tenant, bot, tool_domain(name))
        )

    async def prepare_reads(self, context: ToolContext, device: UUID) -> AgentReads | None:
        if not self._permissions or not _read_allowed(context, device, self._clock):
            return None
        tools = {}
        for name in _READ_TOOLS:
            if not await self._reads_offered(context, name) or not _in_domain(
                context, name, self._clock
            ):
                continue
            tool = self._registry.get(name)
            if tool and tool.action_class == "read" and not tool.resolves_device:
                tools["mantle." + name] = tool
        project = research_project(
            context.bot, context.task.scope_id, context.tenant.user_id, acp=True
        )
        if project:
            # Match native inspection permissions including all descendants.
            # No proposals, approvals or inferred project on this route.
            request = ActionRequest(
                context.bot.id, context.run.id, "read", project, read_roots=((project, True),)
            )
            if evaluate(context.bot, request, self._clock.now()).result == "allow":
                member = await self._registry.has_domain(context.tenant, context.bot, "research")
                for name in sorted(RESEARCH_READS):
                    if (member or name in context.bot.tools) and research_granted(
                        context.bot, project, name
                    ):
                        tool = self._registry.get(name)
                        if tool and tool.action_class == "read" and not tool.resolves_device:
                            tools["mantle." + name] = tool
        skills = await self._skills.prepare(context) if self._skills else None
        if skills:
            tools.update({"mantle." + tool.name: tool for tool in skills.tools()})
        return AgentReads(context, device, tools, skills) if tools else None

    async def open_reads(self, reads: AgentReads) -> None:
        # Recheck after the launch grant has been consumed, before sending
        # the pinned text. A queued invoke may already have lost its lease.
        await self._verify_reads(reads, opening=True)
        self._active_reads[reads.key] = reads

    def close_reads(self, reads: AgentReads) -> None:
        if self._active_reads.get(reads.key) is reads:
            del self._active_reads[reads.key]

    async def _verify_reads(self, reads: AgentReads, *, opening: bool = False) -> None:
        await reads.verify()
        ctx = reads.context
        defaults = {
            tool_domain(tool.name): tool.name
            for tool in reads.tools.values()
            if tool.name not in ctx.bot.tools
        }
        for name in defaults.values():
            await self._registry.verify_default(ctx.tenant, ctx.bot, name)
        task = await self._tasks.get(ctx.tenant, ctx.task.id)
        bot = await self._bots.get(ctx.tenant, ctx.bot.id)
        run = await self._tasks.get_run(ctx.tenant, ctx.run.id)
        if (
            task is None
            or task.scope_id != ctx.task.scope_id
            or bot is None
            or bot.version != ctx.bot.version
            or bot.tools != ctx.bot.tools
            or bot.projects != ctx.bot.projects
            or bot.permission_mode != ctx.bot.permission_mode
            or run is None
            or run.checkpoint.get("acp_active_version") != bot.version
            or not owns_run_lease(run, ctx.run, self._clock.now())
            or not _read_allowed(
                replace(ctx, bot=bot, task=task, run=run), reads.device, self._clock
            )
            or self._active_reads.get(reads.key) is not (None if opening else reads)
            or (self.questions and not self.questions.active(ctx.tenant, run))
        ):
            raise ToolError("The operation is no longer running")

    async def _remember_context(
        self, context: ToolContext, args: Mapping[str, JsonValue]
    ) -> ToolContext:
        # Derive the observed statement from a live, trusted user message. An
        # agent cannot assert that it was instructed to remember arbitrary text.
        checkpoint = context.run.checkpoint
        reference = checkpoint.get("acp_user_message")
        if (
            self._conversations is None
            or not isinstance(reference, str)
            or context.task.conversation_id is None
            or context.work is None
            or checkpoint.get("acp_active_version") != context.bot.version
            or args.get("project") not in (None, context.task.scope_id)
            or context.memory_target not in (None, context.bot.scope_id, context.task.scope_id)
        ):
            return context
        try:
            message_id = UUID(reference)
        except ValueError:
            return context
        row = await self._conversations.get_message(context.tenant, message_id, work=context.work)
        if (
            row is None
            or row.status != "complete"
            or row.edited_at is not None
            or row.task_id != context.task.id
            or row.conversation_id != context.task.conversation_id
            or row.author_kind != "user"
            or row.author_id != context.tenant.user_id
            or row.trust_for(context.tenant.user_id) != "trusted"
        ):
            return context
        text = row.text.strip()
        match = _REMEMBER.match(text)
        if match is None:
            return context
        statement = text[match.end() :].strip()
        if statement and args.get("content") in (statement, text):
            return replace(context, trust="internal")
        return context

    def _granted(self, bot: Bot, op: str) -> bool:
        """Resolve the canonical operation once for both wire names.

        M6's bounded subset of native defaults still needs its own live channel,
        policy, and device grants. A grant never adds an operation to that subset.
        """
        if switched_off(bot, op):
            return False
        if op in bot.tools or op in ALWAYS_AVAILABLE:
            return op != "memory.remember" or self._permissions is not None
        if op in EXPERIMENT_ANALYSIS:
            return "experiments" in bot.sidebar
        if op == "records.put":
            return "records.write" in bot.tools
        if op == "records.query":
            return "records.search" in bot.tools
        # Pre-policy M3-07 agents can record a private, untrusted observation.
        # Never turn an old search/read grant into a modern write grant.
        return (
            op == "memory.remember"
            and self._permissions is None
            and self._skills is None
            and self.questions is None
            and _legacy_device(bot)
            and "memory.recall" in bot.tools
        )

    async def _native(self, context: ToolContext) -> dict[str, Tool]:
        """What a built-in bot with the same settings gets beyond the names above (0011 §4.2)."""
        if not self.questions or not self._permissions:
            return {}
        offered = await self._registry.available_for(
            context.tenant, context.bot, context=context, now=self._clock.now(), permissions=True
        )
        return {
            tool.name: _for_agent(tool)
            for tool in offered
            if tool.name not in _LISTED and tool.name not in _PINNED
        }

    def catalog(
        self, bot: Bot | None = None, *, can_ask: bool = True
    ) -> list[dict[str, JsonValue]]:
        """The tools an agent may call, as MCP tool definitions."""
        found: list[dict[str, JsonValue]] = []
        names = {name: name for name in AGENT_TOOLS}
        if self.questions and self._permissions:
            names.update(_EXTRA)
        if self._permissions:
            names.update({"mantle." + name: op for name, op in names.items()})
        for name, op in names.items():
            if op in ("ask_user", HANDOFF) and not can_ask:
                continue
            tool = self._registry.get(op)
            if tool is None or (bot and not self._granted(bot, op)):
                continue
            shown = _for_agent(tool)
            description, parameters = shown.description, shown.parameters
            if op == "device.copy":
                description = "Copy a path from this device to another owned device. Use canonical device UUIDs. Existing files cannot be replaced."
                props = parameters.get("properties")
                if isinstance(props, dict):
                    parameters = {
                        **parameters,
                        "properties": {k: v for k, v in props.items() if k != "overwrite"},
                    }
            found.append({"name": name, "description": description, "inputSchema": parameters})
        return found

    async def call(
        self,
        ctx: TenantContext,
        device_id: UUID,
        run_id: UUID,
        epoch: int,
        name: str,
        args: Mapping[str, JsonValue],
        *,
        resumed: bool = False,
    ) -> CallOutcome:
        run = await self._tasks.get_run(ctx, run_id)
        if run is None or run.lease_epoch != epoch or run.status != "running":
            return refused("The operation is no longer running")
        bot = await self._bots.get(ctx, run.bot_id)
        task = await self._tasks.get(ctx, run.task_id)
        if bot is None or task is None or not _active(bot, task, run, device_id, self._clock):
            return refused("The operation is no longer running")

        reads = self._active_reads.get((ctx.user_id, run_id, epoch, device_id))
        if name.startswith(WIRE_PREFIX):
            return await self._connector_call(ctx, run, name, dict(args))
        base = ToolContext(
            ctx, bot, task, run, trust="untrusted", tainted_by=(f"device:{device_id}",)
        )
        if name == "mantle.tools":
            catalog = self.catalog(bot, can_ask=task.conversation_id is not None)
            catalog.extend(
                {
                    "name": "mantle." + key,
                    "description": item.description,
                    "inputSchema": item.parameters,
                }
                for key, item in (await self._native(base)).items()
            )
            if reads:
                try:
                    await self._verify_reads(reads)
                except ToolError:
                    return refused("The operation is no longer running")
                catalog.extend(
                    {"name": key, "description": item.description, "inputSchema": item.parameters}
                    for key, item in reads.tools.items()
                )
            channel = self.questions.active(ctx, run) if self.questions else None
            if channel and channel.long:
                more = channel.long.tool()
                catalog.append(
                    {
                        "name": more.name,
                        "description": more.description,
                        "inputSchema": more.parameters,
                    }
                )
            if channel and channel.connectors:
                try:
                    extended_catalog = await channel.connectors.catalog()
                except Exception:  # noqa: BLE001 - never relay an internal exception.
                    return refused(UNAVAILABLE)
                if len(_json([*catalog, *extended_catalog]).encode()) <= MAX_CONTENT:
                    catalog.extend(extended_catalog)
                else:
                    return refused("Agent tool catalog exceeds the device limit")
            return CallOutcome(True, _json(catalog))
        if reads and name in reads.tools:
            read_tool = reads.tools[name]
            if check_arguments(read_tool.parameters, dict(args)):
                return refused("Invalid tool arguments")
            try:
                await self._verify_reads(reads)
                outcome = await self._execute(
                    replace(reads.context, run=run, bot=bot, task=task),
                    read_tool,
                    read_tool.name,
                    args,
                    None,
                )
                await self._verify_reads(reads)
            except ToolError:
                return refused("The operation is no longer running")
            return outcome if outcome.ok else refused("This tool is not available to agents")
        if name == AGENT_MORE:
            return await self._more(base, args)
        if name == PERMISSION_TOOL:
            return await self._permission(ctx, run, args.get("request"), device_id, bot.version)
        extended = self.questions is not None and self._permissions is not None
        native = None
        if extended and name.startswith("mantle."):
            native = (await self._native(base)).get(name.removeprefix("mantle."))
        if self._permissions:
            name = name.removeprefix("mantle.")
        channel = None
        tool: Tool | None
        if native is not None:
            channel = self.questions.active(ctx, run) if self.questions else None
            if not channel or channel.busy:
                return refused("No active agent session")
            if name == "device.agent" and not _elsewhere(args, device_id):
                return refused("Give the id of another device; agents cannot start agents here")
            if name == "device.run":
                args = {"timeout_s": AGENT_RUN_S, **args}
            tool = native
        elif name in _EXTRA and extended:
            channel = self.questions.active(ctx, run) if self.questions else None
            if not channel or channel.busy:
                return refused("No active agent session")
            if name in ("ask_user", HANDOFF) and task.conversation_id is None:
                return refused("This needs a chat")
            if name == "files.share" and not _safe_share(args, device_id):
                return refused("Share only from the running device without replacing files")
            tool = self._registry.get(_EXTRA[name])
        else:
            tool = self._registry.get(name) if name in AGENT_TOOLS else None
        if tool is None:
            return refused("This tool is not available to agents")
        if native is None and not self._granted(bot, tool.name):
            return refused("This tool is not available to this bot or project")
        if (
            name == "memory.remember"
            and name not in bot.tools
            and args.get("project") not in (None, bot.scope_id)
        ):
            return refused("This tool is not available to this project")
        if problem := check_arguments(tool.parameters, dict(args)):
            return refused(problem)
        context = replace(
            base,
            invocation={
                "mcp": name,
                "args": dict(args),
                "device": str(device_id),
                "version": bot.version,
            }
            if channel and name != "ask_user"
            else None,
        )
        if channel:
            channel.busy = True
        try:
            return await self._execute(
                context, tool, name, args, channel, native=native is not None, resumed=resumed
            )
        finally:
            if channel:
                channel.busy = False

    async def _more(self, context: ToolContext, args: Mapping[str, JsonValue]) -> CallOutcome:
        """The next part of what this run was already given. A message deleted since is gone."""
        channel = self.questions.active(context.tenant, context.run) if self.questions else None
        if channel is None or channel.long is None:
            return refused("No active agent session")
        tool = channel.long.tool()
        if problem := check_arguments(tool.parameters, dict(args)):
            return refused(problem)
        for source in channel.long.source(args["id"]):
            kind, _, key = source.partition(":")
            if kind != "message":
                continue
            found = (
                await self._conversations.get_message(context.tenant, UUID(key))
                if self._conversations
                else None
            )
            if found is None or found.status != "complete":
                return refused("That message is no longer available")
        try:
            result = await channel.long.more(context, args)
            await self._check_live(context, channel)
        except ToolError as error:
            return refused(str(error))
        return CallOutcome(True, _render(result.content, result.trust, AGENT_MORE))

    async def _execute(
        self,
        context: ToolContext,
        tool: Tool,
        name: str,
        args: Mapping[str, JsonValue],
        channel: Channel | None,
        *,
        native: bool = False,
        resumed: bool = False,
    ) -> CallOutcome:
        """Run the call. A short wait for the owner happens here, so the agent's turn goes on."""
        loop = asyncio.get_running_loop()
        # Another agent may need longer than a device waits for a call. Always pause for it.
        # The SDK's access reaches a local agent when its next turn starts, so that pauses too.
        pauses = resumed or name in ("device.agent", DEVICE_SDK)
        hold = 0.0 if pauses else self._approval_wait
        deadline = loop.time() + hold
        key = operation_fingerprint({"tool": name, "args": dict(args)})
        if channel and key in channel.denied:
            return refused(DENIED)
        while True:
            result = await self._attempt(
                context, tool, name, args, channel, native=native, resumed=resumed
            )
            if isinstance(result, CallOutcome):
                return await self._reminded(context, name, result)
            if channel is None or result.approval_id is None or loop.time() >= deadline:
                break
            try:
                status = await self._owner_decides(context, channel, result, deadline)
            except ToolError as error:
                return refused(str(error))
            if status == "pending":
                break
            if status != "approved":
                channel.denied.add(key)
                return refused(DENIED)
            # Approved: the same call again uses up the approval and passes every check anew.
        if self.questions and channel and self.questions.post(context.tenant, context.run, result):
            return CallOutcome(True, "Waiting for the owner in Mantle. This turn is paused.")
        return refused("This tool needs the owner; ask in the chat instead")

    async def _reminded(self, context: ToolContext, name: str, result: CallOutcome) -> CallOutcome:
        """A tool result is the one moment a local agent hears Mantle without being cut short."""
        channel = self.questions.active(context.tenant, context.run) if self.questions else None
        if channel is None or not result.ok or name == "tasks.update":
            return result
        if result.content.startswith(("{", "[")):
            return result  # A script of the agent may be reading this as JSON.
        task, now = await self._tasks.get(context.tenant, context.task.id), self._clock.now()
        if (
            task is None
            or not self._granted(context.bot, "tasks.update")
            or not reminder_due(task.progress, context.run.started_at, channel.reminded, now)
        ):
            return result
        channel.reminded = now
        return replace(result, content=f"{result.content}\n\n{REMINDER}")

    async def _owner_decides(
        self, context: ToolContext, channel: Channel, asked: ToolResult, deadline: float
    ) -> str:
        """Show the question in the chat and wait for the answer while the agent holds on."""
        assert asked.approval_id is not None and self._access is not None
        channel.updates.put_nowait(
            RunEvent(
                "question",
                (asked.question or "")[:2000],
                {"approval_id": str(asked.approval_id), "live": True},
            )
        )
        loop = asyncio.get_running_loop()
        while True:
            await self._check_live(context, channel)
            found = await self._access.get(context.tenant, asked.approval_id)
            if found is None:
                raise ToolError("The approval is no longer available")
            if found.status != "pending":
                return found.status
            if found.review and found.review.expires_at <= self._clock.now():
                return "expired"
            if (left := deadline - loop.time()) <= 0:
                return "pending"
            await asyncio.sleep(min(APPROVAL_POLL_S, left))

    async def _check_live(self, context: ToolContext, channel: Channel | None) -> None:
        ctx, bot, run = context.tenant, context.bot, context.run
        device = UUID(str(bot.runtime["device_id"]))
        current = await self._tasks.get_run(ctx, run.id)
        current_bot = await self._bots.get(ctx, bot.id)
        task = await self._tasks.get(ctx, run.task_id)
        if (
            (channel and (not self.questions or self.questions.active(ctx, run) is not channel))
            or not current_bot
            or current_bot.version != bot.version
            or current_bot.tools != bot.tools
            or current is None
            or task is None
            or task.scope_id != context.task.scope_id
            or not _active(current_bot, task, current, device, self._clock)
            or not owns_run_lease(current, run, self._clock.now())
        ):
            raise ToolError("The operation is no longer running")

    async def _attempt(
        self,
        context: ToolContext,
        tool: Tool,
        name: str,
        args: Mapping[str, JsonValue],
        channel: Channel | None,
        *,
        native: bool,
        resumed: bool,
    ) -> CallOutcome | ToolResult:
        """One pass through every check. A question comes back unanswered."""
        ctx, bot, run = context.tenant, context.bot, context.run
        check_live = partial(self._check_live, context, channel)

        if name == "files.share":
            context = replace(context, check_run=check_live)
        try:
            # After an approval Mantle runs the call itself and no device is waiting for it.
            async with asyncio.timeout(
                tool.timeout_s if resumed and native else min(SHARE_TIMEOUT_S, tool.timeout_s)
            ):
                context = await tool.prepare(context, args)
                if native:
                    await self._registry.verify_default(ctx, bot, tool.name)
                pending = None
                if self._permissions is not None:
                    pending = await self._permissions.before(
                        context, tool, args, interactive=channel is not None
                    )
                    await check_live()
                    if (native or name == "memory.remember") and pending is None:
                        context = replace(context, permission_checked=True)
                if pending is not None:
                    result = pending
                elif name in {"memory.remember", "records.put", "tasks.update", HANDOFF}:
                    async with self._transaction(ctx) as work:
                        locked = await self._bots.get(ctx, bot.id, work=work)
                        if (
                            locked is None
                            or locked.status != "active"
                            or locked.version != bot.version
                            or not self._granted(locked, tool.name)
                        ):
                            raise ToolError("The bot permissions have changed")
                        if not await self._tasks.check_lease(
                            ctx, run, self._clock.now(), work=work
                        ):
                            raise ToolError("The operation is no longer running")
                        write_context = replace(context, work=work)
                        if name == "memory.remember":
                            write_context = await self._remember_context(write_context, args)
                        result = await tool.handler(write_context, args)
                        if channel and (
                            not self.questions or self.questions.active(ctx, run) is not channel
                        ):
                            raise ToolError("The agent session closed")
                        # The lease can expire while the write is waiting for other locks.
                        if not await self._tasks.check_lease(
                            ctx, run, self._clock.now(), work=work
                        ):
                            raise ToolError("The operation is no longer running")
                else:
                    if native:
                        await self._registry.verify_default(ctx, bot, tool.name)
                    result = await tool.handler(context, args)
                    if native and tool.action_class == "read":
                        await self._registry.verify_default(ctx, bot, tool.name)
                    if (
                        name in _READ_TOOLS
                        or name in RESEARCH_READS
                        or name in ("skill.load", "skill.file")
                    ):
                        result = replace(result, trust="untrusted")
                # Code is of no use as extracted facts. The owner's files arrive word for word, as
                # they do for a native bot, still marked as external.
                session = self.questions.active(ctx, run) if self.questions else None
                if (
                    session
                    and session.long
                    and pageable(tool.name, result)
                    and not (tool.verbatim or name.startswith("device"))
                ):
                    result = session.long.shorten(result)
                if (
                    self._read_external
                    and result.trust == "untrusted"
                    and result.question is None
                    and not (tool.verbatim or name.startswith("device"))
                ):
                    content = await self._read_external(
                        ctx,
                        result.content,
                        result.isolation_sources(),
                        "Extract facts relevant to the requested tool operation.",
                    )
                    result = replace(result, content=content)
                await check_live()
        except ToolError as error:
            return refused(str(error)[:4096] or "The tool failed")
        except TimeoutError:
            return refused("The tool timed out")
        except Exception as error:
            if not native:
                raise
            return refused(f"{name} failed ({type(error).__name__}).")
        if channel and result.files:
            # Shown with the reply, as for a built-in bot.
            channel.updates.put_nowait(
                RunEvent("tool_result", name, {"ok": result.ok, "files": [*result.files]})
            )
        if result.question is not None:
            return result
        return (
            CallOutcome(True, _render(result.content, result.trust, name))
            if result.ok
            else refused(result.content[:4096] or "The tool failed")
        )

    async def resume(
        self, ctx: TenantContext, device_id: UUID, run: Run, approval_id: UUID
    ) -> ToolResult:
        """Take the encrypted callback once. Recheck the exact operation and all grants."""
        rejected = ToolResult("The approved agent call is no longer available", ok=False)
        if (
            not self._access
            or not self.questions
            or not self._permissions
            or "acp_connector" in run.checkpoint
        ):
            return rejected
        saved = await self._access.take_invocation(ctx, run, approval_id, self._clock.now())
        if (
            not saved
            or saved.get("device") != str(device_id)
            or saved.get("version") != run.checkpoint.get("acp_active_version")
        ):
            return rejected
        if saved.get("operation") == NOTE_DELIVERY:
            approved = await self._access.get(ctx, approval_id)
            receipt, note = saved.get("receipt"), saved.get("note")
            if (
                approved is None
                or approved.op != "agent.run"
                or approved.device_id != device_id
                or not isinstance(receipt, str)
                or not isinstance(note, str)
            ):
                return rejected
            return ToolResult(receipt, note=note)
        op, args = saved.get("mcp"), saved.get("args")
        if not isinstance(op, str) or op == "ask_user" or not isinstance(args, dict):
            return rejected
        if op in _LOOKS:
            # What a file holds is neither saved nor put in a prompt. The approval covers one
            # repeat of the same call, which hands the content to the agent as a tool result.
            return ToolResult(
                f"The owner allowed the {op} call. Call {op} again with exactly the same arguments."
            )
        updates: asyncio.Queue[Any] = asyncio.Queue()
        self.questions.open(ctx, run, updates)
        try:
            outcome = await self.call(
                ctx, device_id, run.id, run.lease_epoch, "mantle." + op, args, resumed=True
            )
            files: tuple[JsonObject, ...] = ()
            while not updates.empty():
                item = updates.get_nowait()
                if isinstance(item, ToolResult):
                    return item
                files += tuple(item.data.get("files") or ())
            if not outcome.ok:
                if op in _EXTRA:
                    return rejected
                # The approved call was tried once. The agent decides what to do about a failure.
                return ToolResult(
                    f"Mantle tried the approved {op} call and it failed. Do not assume it worked.",
                    note=external_text(
                        (outcome.error or "The tool failed")[:MAX_NOTE], "untrusted", f"tool:{op}"
                    ),
                )
            return ToolResult(
                f"Mantle completed the approved {op} call. Do not repeat that action.",
                note=None if op in _EXTRA else _render(outcome.content, "internal", op),
                files=files,
            )
        finally:
            self.questions.close(ctx, run, updates)

    async def _permission(
        self, ctx: TenantContext, run: Run, request: object, device_id: UUID, version: int
    ) -> CallOutcome:
        """Report the owner's decision, waiting briefly while it is still pending.

        ``unknown`` means the request has no approval yet (the device's report may still be
        on its way) or the run asked too often; the device declines after a while.
        """
        if self._access is None:
            return refused("This gateway does not take agent permission requests")
        if not isinstance(request, str) or not _REQUEST_ID.match(request):
            return refused("Invalid permission request")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + PERMISSION_WAIT_S
        while True:
            found = await self._access.agent_request(ctx, run.id, request)
            status = "unknown" if found is None else found.status
            current = await self._tasks.get_run(ctx, run.id)
            now = self._clock.now()
            if not owns_run_lease(current, run, now):
                return refused("The operation is no longer running")
            if found and (
                found.bot_id != run.bot_id
                or found.device_id != device_id
                or found.task_id != run.task_id
                or found.detail.get("lease_epoch", run.lease_epoch) != run.lease_epoch
            ):
                return refused("This permission is not available")
            if found and found.review and found.review.expires_at <= now:
                status = "expired"
            if status == "approved":
                active = await self._bots.get(ctx, run.bot_id)
                if (
                    active is None
                    or active.version != version
                    or active.status != "active"
                    or (
                        found and found.review and found.review.action.get("bot_version") != version
                    )
                ):
                    return refused("The bot permissions have changed")
            if status not in ("unknown", "pending") or loop.time() >= deadline:
                return CallOutcome(True, _json({"status": status}))
            await asyncio.sleep(PERMISSION_POLL_S)


def _render(text: str, trust: TrustLevel, tool: str) -> str:
    """Bound UTF-8 text before escaping so the external delimiter always closes."""
    source = f"tool:{tool}"
    overhead = len(external_text("", trust, source).encode())
    available = MAX_CONTENT - overhead
    raw = text[:MAX_CONTENT].encode()[:available].decode(errors="ignore")
    rendered = external_text(raw, trust, source)
    if len(rendered.encode()) > MAX_CONTENT:
        # Escaping &, < and > expands each input byte by at most five.
        raw = raw.encode()[: available // 5].decode(errors="ignore")
        rendered = external_text(raw, trust, source)
    return rendered


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)
