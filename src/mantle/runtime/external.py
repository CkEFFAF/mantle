"""Local agent bots: a bot whose answers come from a coding agent on one of the owner's
devices, driven through ACP (focus F-02).

The bot's ``runtime`` names the device, the agent and the working folder. Each run sends the
task (and, when the agent session continues, only what the user added since) as one prompt
turn, streams the agent's text into the chat and keeps the ACP session id in the run
checkpoint so a follow-up continues the same session. A new topic gets a new session.
Running the agent needs a folder grant of class ``agent``; without one the bot asks the
owner first.
"""

import asyncio
import json
import logging
import re
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Collection
from contextlib import aclosing, suppress
from dataclasses import dataclass, replace
from datetime import timedelta
from ipaddress import ip_address
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import JsonValue

from mantle.core.executor import agent_choice, in_placement, may_launch
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import RefId, external_text, origin
from mantle.substrate.agents_protocol import AgentMissing, AgentStore
from mantle.substrate.bots_protocol import Bot
from mantle.substrate.device_access_protocol import (
    AGENT_PERMISSION,
    ApprovalDraft,
    ApprovalUse,
    DeviceAccessStore,
    InvalidPath,
    Review,
    normal_path,
    operation_fingerprint,
)
from mantle.substrate.run_limits_protocol import RunLimits, RunLimitStore
from mantle.substrate.tasks_protocol import (
    Run,
    RunNotFound,
    Task,
    TaskChanges,
    TaskConflict,
    TaskFilter,
    TaskNotFound,
    TaskStore,
    Transition,
    owns_run_lease,
)

from .agent import (
    STEER_POLL_S,
    AgentRuntime,
    History,
    ReadExternal,
    RunEvent,
    RunHandle,
    RunPromptUnavailable,
    connector_in_progress,
    owner_spoke,
    tainted_sources,
)
from .agent_connectors import UNAVAILABLE
from .agent_meter import invoke_agent, launch_description, launch_scope, select_adapter
from .agent_questions import AgentQuestions
from .devices import DeviceBridge, DeviceOffline, DeviceView, InvokeOutcome
from .file_changes import changed_files
from .followups import lineage, placed
from .long_results import AGENT_MORE, LongResults, marked
from .model import Message
from .progress import NOTE as PROGRESS_NOTE
from .progress import planned
from .research_context import agent_research_context, is_research_project
from .research_policy import research_project
from .tasks import TaskService
from .tool_permissions import ToolPermissions
from .tools import NOTE_DELIVERY, ToolContext, ToolError, ToolResult, switched_off

if TYPE_CHECKING:
    from .agent_tools import AgentToolCalls

_SESSION = "acp_session"
_PENDING_SESSION = "acp_pending_session"
_DONE = object()


@dataclass(frozen=True, slots=True)
class _Told:
    """The owner said something, or asked to stop, while the agent works."""


@dataclass(frozen=True, slots=True)
class _Opened:
    """The agent's session, known before its turn ends."""

    session: str


_STEER_NOTE = "The user said this while you were working, so your last turn was cut short."


_SENT = "acp_sent_ids"
_BOT_VERSION = "acp_bot_version"
_STEERED = "acp_steered"
"""The user's messages that ended the agent's last turn; its next one starts with them."""
_PLACE = "acp_place"
"""Device and folder of a session the user moved with ``@``; absent for the bot's own."""
_MAX_SENT = 1024
MAX_TRUSTED_REQUESTS = 2000
"""With full trust nobody is asked, so a long task may make many more requests."""
_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_ADDRESS = re.compile(r"[a-z][a-z0-9+.-]*://[^\s\"'<>`]*", re.I)
_SEARCHING = re.compile(r"(?:web )?search\b", re.I)
_PUBLIC_NAME = re.compile(r"(?:[a-z0-9_-]+\.)+[a-z][a-z0-9-]*[a-z0-9]", re.I)
_LOCAL = (".local", ".internal", ".lan", ".home", ".localhost", ".home.arpa", ".intranet", ".corp")
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _Permission:
    """A permission request the agent made mid-turn, as the device reported it."""

    request: str
    title: str
    kind: str
    paths: tuple[str, ...]

    @classmethod
    def parse(cls, update: dict[str, Any]) -> "_Permission | None":
        request = update.get("request")
        if not isinstance(request, str) or not _REQUEST_ID.match(request):
            return None
        paths = update.get("paths")
        return cls(
            request,
            str(update.get("title") or "a tool")[:300],
            str(update.get("kind") or "")[:40],
            tuple(str(p)[:500] for p in paths[:5]) if isinstance(paths, list) else (),
        )

    def web(self) -> bool:
        """A web search, or a public page whose whole address the request shows (0020 §7)."""
        if self.kind != "fetch" or self.paths or len(self.title) >= 300:
            return False
        if _SEARCHING.match(self.title):
            return True
        addresses = _ADDRESS.findall(self.title)
        for address in addresses:
            if "\\" in address:
                return False  # Browsers and this parser disagree about what follows.
            try:
                host = (urlsplit(address).hostname or "").rstrip(".")
            except ValueError:
                return False
            with suppress(ValueError):
                if not ip_address(host).is_global:
                    return False
                continue
            # A bare name or a local suffix is a machine on the owner's own network.
            if not _PUBLIC_NAME.fullmatch(host) or host.endswith(_LOCAL):
                return False
        return bool(addresses)

    def question(self, agent: str, device: str) -> str:
        lines = [f"The {agent} agent on {device} asks to: {self.title}"]
        if self.kind:
            lines.append(f"Kind: {self.kind}")
        lines += [f"Path: {path}" for path in self.paths]

        return "\n".join(lines)[:1500]


@dataclass(frozen=True, slots=True)
class AgentBrief:
    text: str
    ids: frozenset[UUID]
    tainted_by: tuple[RefId, ...] = ()
    report_use: Callable[[str], Awaitable[None]] | None = None


_WHY_SWITCHED = {
    "device_offline": "设备离线",
    "agent_missing": "设备上没有检测到这个 Agent",
    "quota_exhausted": "本地 Agent 的额度已用完",
}

type PrepareBriefs = Callable[
    [RunHandle, str, frozenset[UUID] | None], Awaitable[tuple[AgentBrief, AgentBrief | None]]
]


@dataclass(frozen=True, slots=True)
class _Session:
    id: str
    sent: frozenset[UUID]
    task_id: UUID


def _resume(checkpoint: JsonObject, version: int, briefed: bool, task_id: UUID) -> _Session | None:
    session = checkpoint.get(_SESSION)
    if not isinstance(session, str) or not session or len(session) > 1024:
        return None
    if checkpoint.get(_BOT_VERSION) != version or (_SENT in checkpoint) != briefed:
        return None
    sent = checkpoint.get(_SENT, [])
    if not isinstance(sent, list) or len(sent) >= _MAX_SENT:
        return None
    try:
        return _Session(session, frozenset(UUID(str(item)) for item in sent), task_id)
    except ValueError:
        return None


def is_external(handle: RunHandle) -> bool:
    return handle.bot.runtime.get("kind") in ("acp", "local_agent")


class ExternalRuntime:
    def __init__(
        self,
        *,
        bridge: DeviceBridge,
        access: DeviceAccessStore,
        tasks: TaskStore,
        service: TaskService,
        clock: Clock,
        ids: IdSource,
        history: History,
        prepare_briefs: PrepareBriefs | None = None,
        background: Callable[[TenantContext, Task, bool], Awaitable[list[Message]]] | None = None,
        followed: History | None = None,
        permissions: ToolPermissions | None = None,
        read_external: ReadExternal | None = None,
        ledger: AgentStore | None = None,
        questions: AgentQuestions | None = None,
        agent_tools: "AgentToolCalls | None" = None,
        confirm_absence: Callable[[TenantContext, UUID, str, bool], Awaitable[bool]] | None = None,
        used_up: Callable[[TenantContext, UUID, str, str], Awaitable[bool]] | None = None,
        resume_mcp: Callable[[TenantContext, UUID, Run, UUID], Awaitable[ToolResult]] | None = None,
        run_limits: RunLimitStore | None = None,
    ) -> None:
        self._run_limits = run_limits
        self._questions = questions
        self._agent_tools = agent_tools
        self._confirm_absence = confirm_absence
        self._used_up = used_up
        self._resume_mcp = resume_mcp
        self._ledger = ledger
        self._permissions = permissions
        self._read_external = read_external
        self._bridge = bridge
        self._access = access
        self._tasks = tasks
        self._service = service
        self._clock = clock
        self._ids = ids
        self._history = history
        self._prepare_briefs = prepare_briefs
        self._background = background
        self._followed = followed

    async def _end(self, handle: RunHandle, change: Transition) -> None:
        with suppress(RunNotFound, TaskConflict, TaskNotFound):
            await self._service.move(handle.tenant, handle.task.id, change, lease=handle.run)

    async def _told(self, handle: RunHandle) -> tuple[bool, list[str]]:
        """Take what was said since: whether to stop, and the ids of the messages."""
        taken = await self._tasks.take_steering(
            handle.tenant, handle.run.id, self._clock.now(), lease=handle.run
        )
        stop = any(item.kind == "interrupt" for item in taken)
        return stop, [str(item.message_id) for item in taken if item.message_id is not None]

    async def _planned(self, handle: RunHandle, plan: JsonObject) -> None:
        """Show the agent's own plan as the task's steps. Losing one update is harmless."""
        titles, states = plan.get("titles"), plan.get("states")
        task = await self._tasks.get(handle.tenant, handle.task.id)
        if task is None or not isinstance(titles, list) or not isinstance(states, list):
            return
        now = self._clock.now()
        if (progress := planned(task.progress, titles, states, now)) is None:
            return
        with suppress(TaskConflict, TaskNotFound):
            await self._tasks.update(
                handle.tenant, task.id, TaskChanges(progress=progress), task.version, now
            )

    async def _listen(self, handle: RunHandle, updates: "asyncio.Queue[Any]") -> None:
        while True:
            await owner_spoke(self._tasks, handle.tenant, handle.run.id)
            run = await self._tasks.get_run(handle.tenant, handle.run.id)
            if run is None or not connector_in_progress(run):
                return await updates.put(_Told())
            # An external operation is under way: its outcome must be saved first.
            await asyncio.sleep(STEER_POLL_S)

    async def _save_sources(
        self,
        handle: RunHandle,
        sources: set[RefId],
        *,
        continuing_session: str | None = None,
        approval_id: UUID | None = None,
        mcp_pending: bool = False,
        pending_connector: str | None = None,
        standing: bool = False,
        delivery: bool = False,
        user_message: str | None = None,
    ) -> None:
        run = handle.run
        checkpoint = dict(run.checkpoint)
        checkpoint["acp_active_version"] = handle.bot.version
        checkpoint.pop("approval_id", None)
        checkpoint.pop("mcp_pending", None)
        checkpoint.pop("acp_connector", None)
        checkpoint.pop("acp_standing", None)
        checkpoint.pop("acp_delivery", None)
        if mcp_pending and approval_id:
            checkpoint["mcp_pending"] = True
            if pending_connector:
                checkpoint["acp_connector"] = pending_connector
                checkpoint["acp_standing"] = standing
                if delivery:
                    checkpoint["acp_delivery"] = True
        if approval_id is not None:
            checkpoint["approval_id"] = str(approval_id)
        checkpoint.pop("acp_user_message", None)
        if user_message is not None:
            checkpoint["acp_user_message"] = user_message
        checkpoint.pop(_PENDING_SESSION, None)
        if continuing_session is not None:
            checkpoint[_PENDING_SESSION] = continuing_session
        if approval_id is None:
            # The turn that starts now carries them.
            checkpoint.pop(_STEERED, None)
        await self._tasks.checkpoint(
            handle.tenant,
            run.id,
            checkpoint,
            None,
            fence=(run, self._clock.now()),
            tainted_by=sources,
        )

    @staticmethod
    def _keep_session(
        checkpoint: JsonObject,
        session: str,
        bot: Bot,
        place: str | None,
        sent: frozenset[UUID] | None,
    ) -> None:
        for key in (_PLACE, _PENDING_SESSION, _SENT):
            checkpoint.pop(key, None)
        checkpoint[_SESSION] = session
        checkpoint[_BOT_VERSION] = bot.version
        if place is not None:
            checkpoint[_PLACE] = place
        if sent is not None:
            checkpoint[_SENT] = [str(item) for item in sorted(sent)]

    async def _session(
        self, handle: RunHandle, briefed: bool, place: str | None
    ) -> _Session | None:
        """The ACP session to continue: this task's, else that of the work it follows up. An
        agent session belongs to its folder: work sent elsewhere has one of its own."""
        saved = await self._session_checkpoint(handle, lambda c: c.get(_PLACE) == place)
        if saved is None:
            return None
        checkpoint, task_id = saved
        return _resume(checkpoint, handle.bot.version, briefed, task_id)

    async def _session_checkpoint(
        self, handle: RunHandle, fits: Callable[[JsonObject], bool] = lambda _: True
    ) -> tuple[JsonObject, UUID] | None:
        if _SESSION in handle.run.checkpoint and fits(handle.run.checkpoint):
            return handle.run.checkpoint, handle.task.id
        ctx, task = handle.tenant, handle.task
        for task_id in [task.id, *(other.id for other in await self._related(handle))]:
            for run in reversed(await self._tasks.runs(ctx, task_id)):
                if _SESSION in run.checkpoint and fits(run.checkpoint):
                    return run.checkpoint, task_id
        return None

    @staticmethod
    def _prompt(
        handle: RunHandle,
        turns: list[Message],
        continuing: bool,
        *,
        briefed: bool = False,
        fallback: bool = False,
        steered: Collection[str] = (),
    ) -> tuple[str, set[RefId], str | None]:
        task = handle.task
        if continuing or (briefed and not fallback):
            # The agent remembers its session: send what the user said after its last reply.
            # A message that cut the reply short may be older than the end of that reply.
            fresh: list[Message] = []
            replied = False
            for turn in reversed(turns):
                if turn.role == "assistant":
                    replied = True
                    if not steered:
                        break
                elif turn.role == "user" and (
                    not replied
                    or any(ref.removeprefix("message:") in steered for ref in turn.references)
                ):
                    fresh.append(turn)
            if not fresh and briefed:
                latest = next((turn for turn in reversed(turns) if turn.role == "user"), None)
                if latest is not None:
                    fresh.append(latest)
            if fresh:
                current = fresh[0]
                ref = (
                    current.references[0]
                    if current.references and current.trust == "trusted"
                    else ""
                )
                message_id = ref.removeprefix("message:") if ref.startswith("message:") else None
                return (
                    "\n\n".join(
                        external_text(turn.content, turn.trust, f"run:{handle.run.id}")
                        if briefed
                        else turn.content
                        for turn in reversed(fresh)
                    ),
                    tainted_sources(fresh, f"run:{handle.run.id}"),
                    message_id,
                )
        recent = [t for t in turns[-12:] if t.role in ("user", "assistant")]
        sources = tainted_sources(recent, f"run:{handle.run.id}")
        if briefed and fallback and recent:
            history = "\n".join(
                f"{'User' if t.role == 'user' else 'You'}: "
                + external_text(t.content, t.trust, f"run:{handle.run.id}")
                for t in recent
            )
            return f"Recent task conversation:\n{history}", sources, None
        if briefed:
            recent = []
        source_message = task.created_by.get("message_id")
        if isinstance(source_message, str) and task.created_by.get("trust") != "trusted":
            sources.add(f"message:{source_message}")
        context = "\n".join(f"{'User' if t.role == 'user' else 'You'}: {t.content}" for t in recent)
        request = task.title if not task.description else f"{task.title}\n\n{task.description}"
        if task.untrusted_handoff or (
            briefed and (sources or task.request_trust(handle.tenant.user_id) == "untrusted")
        ):
            source = f"task:{task.id}"
            sources.add(source)
            request = external_text(request, "untrusted", source)
        if context:
            return f"{request}\n\nRecent conversation:\n{context}", sources, None
        return request, sources, None

    async def _others(self, handle: RunHandle) -> list[Task]:
        """This bot's other tasks in the same conversation, newest first."""
        ctx, task = handle.tenant, handle.task
        if task.conversation_id is None:
            return []
        found = await self._tasks.list_tasks(
            ctx, TaskFilter(bot_id=task.bot_id, conversation_id=task.conversation_id), limit=20
        )
        return [t for t in found if t.id != task.id and t.conversation_id == task.conversation_id]

    async def _related(self, handle: RunHandle) -> list[Task]:
        """The tasks whose agent session this one may use, newest first."""
        if placed(handle.task):
            # A new topic starts a clean session. Unrelated work would only be noise in it.
            return list(await lineage(self._tasks, handle.tenant, handle.task))
        # Nobody decided for triggers and older tasks: keep the bot's latest session here.
        return await self._others(handle)

    async def _unfinished_session(self, handle: RunHandle) -> bool:
        """An earlier turn of the agent here that did not end well may still matter to it."""
        if _SESSION in handle.run.checkpoint:
            return True
        ended = [handle.task, *await self._others(handle)]
        for task in ended:
            if task.id != handle.task.id and task.status == "done":
                continue
            for run in await self._tasks.runs(handle.tenant, task.id):
                if _SESSION in run.checkpoint:
                    return True
        return False

    async def _stood_in(self, handle: RunHandle, saved: "_Session | None") -> bool:
        """Whether the built-in model answered here since the agent's session last ran."""
        others = await self._related(handle)
        since = next((t.created_at for t in others if saved and t.id == saved.task_id), None)
        if saved is not None and saved.task_id == handle.task.id:
            since = handle.task.created_at
        return any(
            "executor_fallback" in t.progress and (since is None or t.created_at >= since)
            for t in others
        )

    async def _without_agent(
        self, ctx: TenantContext, device_id: UUID, agent: str
    ) -> DeviceView | None:
        """The named device, when it is known not to have this agent.

        An agent is signed in on few devices. It then stays on its own one and reaches the
        files through Mantle's device tools. An unknown inventory is not an absence."""
        device = next((d for d in await self._bridge.devices(ctx) if d.id == device_id), None)
        if device is None:
            return None
        # "codex-local" is one device's own name for it; elsewhere it is plain "codex".
        for name in dict.fromkeys((agent, agent.split("-", 1)[0])):
            try:
                await select_adapter(
                    self._ledger, ctx, device, name, policy=self._permissions is not None
                )
            except AgentMissing:
                continue
            return None
        return device

    async def _can_switch(
        self,
        handle: RunHandle,
        device: UUID,
        cwd: str,
        agent: str,
    ) -> bool:
        """Only an untouched first turn. An ACP interruption may have side effects."""
        bot, run, ctx = handle.bot, handle.run, handle.tenant
        if (
            bot.runtime.get("fallback") != "native"
            or not self._permissions
            or not in_placement(device, bot.home_device, bot.allowed_devices)
            or run.attempt != 1
            or run.checkpoint
            or handle.task.has_device_job
            or handle.task.trigger_id
            or handle.task.workflow_run_id
            or await self._unfinished_session(handle)
        ):
            return False
        current = await self._tasks.get_run(ctx, run.id)
        if not current or current.checkpoint or not owns_run_lease(current, run, self._clock.now()):
            return False
        # No output has been received from this device. Check the configured operation
        # without fabricating device taint. A real local launch still uses its own review.
        try:
            check = await self._permissions.device(
                ToolContext(ctx, bot, handle.task, run),
                device,
                "agent.run",
                {"agent": agent, "cwd": cwd, "task": str(handle.task.id)},
                "Check local executor before switching to a server model",
            )
        except ToolError:
            return False
        if check.use.explicit:
            # The owner approves each start on the device, so there is no standing grant to
            # look for. Nothing starts there now, and the owner chose the stand-in beforehand.
            return True
        return await self._access.use(ctx, device, "agent", cwd, bot.id, consume=False) is not None

    async def _switch(
        self,
        handle: RunHandle,
        reason: str,
        native: AgentRuntime,
    ) -> AsyncGenerator[RunEvent, None]:
        # Persist the notice under the same lease before opening the billed route.
        run = handle.run
        marker: JsonObject = {
            "from": "local_agent",
            "to": "native",
            "reason": reason,
            "bot_version": handle.bot.version,
            "may_charge": True,
        }
        checkpoint: JsonObject = {"executor_fallback": marker}
        await self._tasks.checkpoint(
            handle.tenant,
            run.id,
            checkpoint,
            {**handle.task.progress, "executor_fallback": marker},
            fence=(run, self._clock.now()),
        )
        yield RunEvent(
            "message",
            f"{_WHY_SWITCHED[reason]}，已按你的设置切换到服务器模型，可能产生费用。",
            checkpoint,
        )
        switched = replace(handle, run=replace(run, checkpoint=checkpoint))
        async with aclosing(native.execute(switched)) as generated:
            async for event in generated:
                yield event

    async def execute(
        self, handle: RunHandle, *, native: AgentRuntime | None = None
    ) -> AsyncGenerator[RunEvent, None]:
        ctx, bot = handle.tenant, handle.bot
        if connector_in_progress(handle.run):
            yield RunEvent("error", UNAVAILABLE, {"code": "connector_unavailable"})
            await self._end(handle, Transition("failed", error_code="connector_unavailable"))
            return
        project = None
        if handle.task.conversation_id is not None and is_research_project(handle.task.scope_id):
            project = research_project(bot, handle.task.scope_id, ctx.user_id, acp=True)
            if project is None:
                yield RunEvent(
                    "error", "Research project is outside the bot's access", {"code": "forbidden"}
                )
                await self._end(handle, Transition("failed", error_code="agent_forbidden"))
                return
        marker = handle.run.checkpoint.get("executor_fallback")
        if marker is not None:
            # Continue an explicitly switched turn on its chosen executor only.
            if (
                native is None
                or not isinstance(marker, dict)
                or marker.get("to") != "native"
                or marker.get("from") != "local_agent"
                or marker.get("bot_version") != bot.version
                or bot.runtime.get("fallback") != "native"
                or handle.run.attempt != 1
                or any(k.startswith(("acp_", "mcp_")) for k in handle.run.checkpoint)
            ):
                yield RunEvent(
                    "error", "The executor changed. Start a new task.", {"code": "agent_config"}
                )
                await self._end(handle, Transition("failed", error_code="agent_config"))
                return
            async with aclosing(native.execute(handle)) as generated:
                async for native_event in generated:
                    yield native_event
            return
        spec = bot.runtime
        try:
            device_id = UUID(str(spec.get("device_id")))
            cwd = normal_path(str(spec.get("cwd", "")))
            agent = str(spec.get("agent", ""))
            if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", agent):
                raise ValueError
        except (ValueError, InvalidPath):
            yield RunEvent("error", "This bot's agent settings are incomplete", {"code": "config"})
            await self._end(handle, Transition("failed", error_code="agent_config"))
            return
        own = (device_id, cwd)
        moved = False
        there: DeviceView | None = None
        if isinstance(wanted := handle.task.created_by.get("place"), dict):
            # The owner named this device in the message; only an explicit list rules it out.
            try:
                named = UUID(str(wanted.get("device_id")))
                folder = normal_path(str(wanted["path"])) if wanted.get("path") else None
                if named != device_id:
                    there = await self._without_agent(ctx, named, agent)
                if there is None:
                    moved = named != device_id
                    if moved and folder is None:
                        raise ValueError
                    device_id, cwd = named, folder or cwd
            except (ValueError, InvalidPath):
                yield RunEvent(
                    "error", "请在 @设备 时选好工作文件夹，再发一次。", {"code": "device_folder"}
                )
                await self._end(handle, Transition("failed", error_code="device_folder"))
                return
        place = None if (device_id, cwd) == own else f"{device_id}|{cwd}"
        if (
            bot.allowed_devices and device_id not in bot.allowed_devices
            if moved
            else not may_launch(spec, device_id, bot.home_device, bot.allowed_devices)
        ):
            yield RunEvent(
                "error", "Agent device is outside the bot placement", {"code": "forbidden"}
            )
            await self._end(handle, Transition("failed", error_code="agent_forbidden"))
            return
        device = next((d for d in await self._bridge.devices(ctx) if d.id == device_id), None)
        if device is None:
            yield RunEvent("error", "The bot's device is no longer enrolled", {"code": "device"})
            await self._end(handle, Transition("failed", error_code="device_missing"))
            return
        device_ref = f"device:{device_id}"
        device_source = origin("device", device_ref)
        resumed_entry = None
        connector_note = None
        resumed_note = None
        pending_alias = handle.run.checkpoint.get("acp_connector")
        delivering = handle.run.checkpoint.get("acp_delivery") is True
        if "acp_connector" in handle.run.checkpoint:
            try:
                if (
                    not self._agent_tools
                    or not self._permissions
                    or not device.online
                    or not {"acp", "call.v1"} <= device.features
                    or handle.run.checkpoint.get("mcp_pending") is not True
                    or handle.run.checkpoint.get("acp_active_version") != bot.version
                ):
                    raise ToolError(UNAVAILABLE)
                adapter = await select_adapter(self._ledger, ctx, device, agent, policy=True)
                if launch_scope(adapter):
                    raise ToolError(UNAVAILABLE)
                # The approval covers only the server operation. This never grants
                # a new agent.run or a folder. The normal launch gate below still applies.
                result, resumed_entry = await self._agent_tools.resume_connector(
                    ctx, device_id, handle.run, self._bridge
                )
                connector_note = result.content
                receipt = "Mantle completed the approved external operation. Do not repeat it."
                checkpoint_after = {**handle.run.checkpoint, "mcp_completed": receipt}
                for field in (
                    "approval_id",
                    "mcp_pending",
                    "acp_connector",
                    "acp_standing",
                    "acp_delivery",
                ):
                    checkpoint_after.pop(field, None)
                taint = {*handle.run.tainted_by, device_ref, *result.references}
                handle = replace(
                    handle,
                    run=replace(
                        handle.run, checkpoint=checkpoint_after, tainted_by=tuple(sorted(taint))
                    ),
                )
                await self._save_sources(handle, taint)
            except Exception:  # noqa: BLE001 - connector details must not reach the transcript.
                yield RunEvent("error", UNAVAILABLE, {"code": "connector_unavailable"})
                await self._end(handle, Transition("failed", error_code="connector_unavailable"))
                return
        elif handle.run.checkpoint.get("mcp_pending") is True:
            pending_key = handle.run.checkpoint.get("approval_id")
            if self._resume_mcp and isinstance(pending_key, str):
                result = await self._resume_mcp(ctx, device_id, handle.run, UUID(pending_key))
            else:
                result = ToolResult("Missing approved call", ok=False)
            if not result.ok:
                yield RunEvent(
                    "error",
                    "Could not resume the approved agent operation",
                    {"code": "agent_resume"},
                )
                await self._end(handle, Transition("failed", error_code="agent_resume"))
                return
            if result.approval_id and result.question:
                await self._save_sources(
                    handle, {device_ref}, approval_id=result.approval_id, mcp_pending=True
                )
                yield RunEvent(
                    "question",
                    result.question,
                    {"approval_id": str(result.approval_id), "wait_on": "approval"},
                    "untrusted",
                    device_source,
                )
                await self._end(handle, Transition("waiting", "approval", result.question[:500]))
                return
            resumed_note = result.note
            if result.files:
                yield RunEvent(
                    "tool_result",
                    "completed",
                    {"ok": True, "files": [*result.files]},
                    "untrusted",
                    device_source,
                )
            checkpoint_after = {**handle.run.checkpoint, "mcp_completed": result.content}
            checkpoint_after.pop("approval_id", None)
            checkpoint_after.pop("mcp_pending", None)
            handle = replace(handle, run=replace(handle.run, checkpoint=checkpoint_after))
            await self._save_sources(handle, {device_ref})
        unavailable = not device.online
        reason = f"{device.name} is offline"
        if (
            native is not None
            and self._confirm_absence is not None
            and (unavailable or "agents.v1" in device.features)
            and await self._can_switch(handle, device_id, cwd, agent)
        ):
            try:
                confirmed = await self._confirm_absence(ctx, device_id, agent, unavailable)
            except (DeviceOffline, TimeoutError):
                confirmed = False
                unavailable = True
                reason = "The local agent inventory is unavailable"
            except PermissionError:
                yield RunEvent("error", "The local agent is unavailable", {"code": "agent_config"})
                await self._end(handle, Transition("failed", error_code="agent_config"))
                return
            if confirmed:
                if await self._can_switch(handle, device_id, cwd, agent):
                    cause = "device_offline" if unavailable else "agent_missing"
                    async with aclosing(self._switch(handle, cause, native)) as switched:
                        async for switch_event in switched:
                            yield switch_event
                    return
                unavailable = True
                reason = "The local agent is unavailable"
        if (
            not unavailable
            and native is not None
            and self._used_up is not None
            and await self._can_switch(handle, device_id, cwd, agent)
            and await self._used_up(ctx, device_id, agent, cwd)
            # Asking takes seconds: the grant, the lease and the run are checked again.
            and await self._can_switch(handle, device_id, cwd, agent)
        ):
            async with aclosing(self._switch(handle, "quota_exhausted", native)) as switched:
                async for switch_event in switched:
                    yield switch_event
            return
        if unavailable:
            await self._save_sources(handle, {device_ref})
            yield RunEvent("question", reason, {"wait_on": "device"}, "untrusted", device_source)
            await self._end(handle, Transition("waiting", "device", reason))
            return
        try:
            try:
                install = await select_adapter(
                    self._ledger, ctx, device, agent, policy=self._permissions is not None
                )
            except AgentMissing:
                # "codex-local" is this device's own name for it; elsewhere it is plain "codex".
                if not moved or "-" not in agent:
                    raise
                agent = agent.split("-", 1)[0]
                install = await select_adapter(
                    self._ledger, ctx, device, agent, policy=self._permissions is not None
                )
        except AgentMissing:
            if moved:
                yield RunEvent(
                    "error",
                    f"「{device.name}」上的 {agent} 刚刚变得不可用，请再发一次。",
                    {"code": "agent_missing"},
                    "untrusted",
                    device_source,
                )
                await self._end(handle, Transition("failed", error_code="agent_missing"))
                return
            if self._ledger is not None and "agents.v1" in device.features:
                items = await self._ledger.installs(ctx, device_id)
                if not any(
                    i.adapter == agent and (i.available or i.auth_status == "needs_login")
                    for i in items
                ):
                    reason = "The local agent is not installed"
                    await self._save_sources(handle, {device_ref})
                    yield RunEvent("question", reason, {"wait_on": "device"})
                    await self._end(handle, Transition("waiting", "device", reason))
                    return
            yield RunEvent(
                "error",
                "Refresh agent inventory and check the policy settings",
                {"code": "agent_config"},
            )
            await self._end(handle, Transition("failed", error_code="agent_config"))
            return
        scope = launch_scope(install)
        suffix = launch_description(install)
        fingerprint = operation_fingerprint({"agent": agent, "cwd": cwd, **scope})
        approval_use = ApprovalUse(handle.task.id, "agent.run", fingerprint)
        check = None
        if self._permissions is not None:
            context = ToolContext(
                ctx, bot, handle.task, handle.run, "untrusted", tainted_by=(device_ref,)
            )
            try:
                check = await self._permissions.device(
                    context,
                    device_id,
                    "agent.run",
                    {"agent": agent, "cwd": cwd, "task": str(handle.task.id), **scope},
                    f"Run {agent} in {cwd} on {device.name}{suffix}",
                )
            except ToolError:
                yield RunEvent("error", "Agent launch denied by bot policy", {"code": "forbidden"})
                await self._end(handle, Transition("failed", error_code="agent_forbidden"))
                return
            approval_use = check.use
            fingerprint = approval_use.fingerprint
        root = await self._access.use(
            ctx, device_id, "agent", cwd, bot.id, approval_use, consume=False
        )
        if root is None:
            if delivering:
                yield RunEvent("error", UNAVAILABLE, {"code": "connector_unavailable"})
                await self._end(handle, Transition("failed", error_code="connector_unavailable"))
                return
            # A one-shot launch was consumed by the previous agent invocation.
            # Seal only isolated facts to a separate launch review. Never repeat
            # the approved external operation to reconstruct its result.
            delivery: JsonObject | None = None
            if connector_note and isinstance(pending_alias, str):
                delivery = {
                    "operation": "connector.delivery",
                    "alias": pending_alias,
                    "facts": connector_note,
                    "device": str(device_id),
                    "lease_device": str(handle.run.device_id),
                    "version": bot.version,
                }
            elif resumed_note:
                delivery = {
                    "operation": NOTE_DELIVERY,
                    "receipt": result.content,
                    "note": resumed_note,
                    "device": str(device_id),
                    "version": bot.version,
                }
            approval = await self._access.request(
                ctx,
                ApprovalDraft(
                    self._ids(),
                    device_id,
                    bot.id,
                    "agent.run",
                    cwd,
                    handle.task.id,
                    handle.run.id,
                    {
                        "agent": agent,
                        "device_name": device.name,
                        "fingerprint": fingerprint,
                        "lease_epoch": handle.run.lease_epoch,
                    },
                    check.review if check else None,
                    delivery,
                ),
                self._clock.now(),
            )
            question = f"May {bot.name} run the {agent} agent in {cwd} on {device.name}{suffix}?"
            await self._save_sources(
                handle,
                {device_ref},
                approval_id=approval.id,
                mcp_pending=delivery is not None,
                pending_connector=pending_alias if isinstance(pending_alias, str) else None,
                delivery=delivery is not None,
            )
            yield RunEvent(
                "question",
                question,
                {"approval_id": str(approval.id), "wait_on": "approval"},
                "untrusted",
                device_source,
            )
            await self._end(handle, Transition("waiting", "approval", question[:500]))
            return
        briefed = self._prepare_briefs is not None and {"brief.v1", "call.v1"} <= device.features
        long = None
        if briefed and self._questions is not None and self._permissions is not None:
            # A continued session still has the notes of earlier runs, so ids do not repeat.
            long = LongResults(f"r{handle.run.id.hex[-6:]}-", AGENT_MORE)

        async def outside(text: str, refs: tuple[str, ...]) -> str:
            assert self._read_external is not None
            if long is not None and not marked(refs):
                text = long.give(text, refs)
            return await self._read_external(ctx, text, refs, "Extract relevant facts.")

        saved = None if scope else await self._session(handle, briefed, place)
        session = saved.id if saved is not None else None

        async def history(task: Task, load: History = self._history) -> list[Message]:
            turns = await load(ctx, task)
            if self._read_external is None:
                return turns
            for i, turn in enumerate(turns):
                if turn.trust == "untrusted":
                    text = await outside(turn.content, (*turn.references, *turn.external_sources))
                    if not briefed:
                        text = external_text(text, turn.trust, f"run:{handle.run.id}")
                    turns[i] = replace(turn, content=text)
            return turns

        # What the user added before the agent starts is simply part of the request.
        stop, told = await self._told(handle)
        if stop:
            yield RunEvent("steered", data={"stop": True})
            return
        earlier = handle.run.checkpoint.get(_STEERED)
        steered = {*(str(key) for key in (earlier if isinstance(earlier, list) else ())), *told}
        turns = await history(handle.task)
        if self._read_external:
            task = handle.task
            if task.untrusted_handoff or (
                task.created_by.get("message_id") and task.created_by.get("trust") != "trusted"
            ):
                request = (
                    task.title if not task.description else f"{task.title}\n\n{task.description}"
                )
                text = await outside(
                    request,
                    (f"task:{task.id}", *(tag for turn in turns for tag in turn.external_sources)),
                )
                handle = replace(handle, task=replace(task, title=text, description=""))
        if (
            briefed
            and handle.task.created_by.get("message_id")
            and not any(turn.role == "user" for turn in turns)
        ):
            yield RunEvent("error", "The agent request is no longer available", {"code": "context"})
            await self._end(handle, Transition("failed", error_code="agent_context"))
            return
        prompt, sources, request_id = self._prompt(
            handle,
            turns,
            session is not None,
            briefed=briefed,
            # Cut short before its session was known: tell the new one everything.
            fallback=isinstance(earlier, list) and session is None,
            steered=steered,
        )
        if isinstance(earlier, list) and session is not None:
            prompt = f"{_STEER_NOTE}\n\n{prompt}"
        # The work this follows up. Its session, when there is one, already holds these turns.
        before = await history(handle.task, self._followed) if self._followed else []
        limits = await self._run_limits.get(ctx) if self._run_limits else RunLimits()
        args: dict[str, JsonValue] = {
            "agent": agent,
            "cwd": cwd,
            "allowed_root": root,
            "prompt": prompt,
            "timeout_s": 60.0 * limits.agent_minutes,
            **agent_choice(spec),
            **scope,
        }
        research = agent_research_context(
            project, handle.task.conversation_id, bot.id, handle.task.id
        )
        if research is not None and not scope:
            args["research"] = research[0]
            preface = research[1]
        else:
            preface = ""
        if saved is not None:
            args["session_id"] = saved.id
            fallback_turns = turns
            if before:
                fallback_turns = [*before, *turns]
            elif briefed and saved.task_id != handle.task.id:
                prior = await self._tasks.get(ctx, saved.task_id)
                if (
                    prior is not None
                    and prior.bot_id == bot.id
                    and prior.conversation_id == handle.task.conversation_id
                    and prior.scope_id == handle.task.scope_id
                ):
                    fallback_turns = [*await history(prior), *turns]
            args["fallback_prompt"], additional, _ = self._prompt(
                handle, fallback_turns, False, briefed=briefed, fallback=True
            )
            if briefed and before and not turns:
                args["fallback_prompt"] = f"{args['fallback_prompt']}\n\n{prompt}"
            sources.update(additional)
        if before and (saved is None or await self._stood_in(handle, saved)):
            # No session to continue, or the built-in model answered since: say what was said.
            text, additional, _ = self._prompt(
                handle, [*before, *turns], False, briefed=briefed, fallback=True
            )
            args["prompt"] = f"{text}\n\n{prompt}" if briefed and not turns else text
            sources.update(additional)
        reads = None
        # Mantle's own tools are bound to the bot's configured device.
        if (
            self._agent_tools
            and self._permissions
            and not scope
            and not moved
            and "call.v1" in device.features
        ):
            try:
                reads = await self._agent_tools.prepare_reads(
                    ToolContext(
                        ctx, bot, handle.task, handle.run, "untrusted", tainted_by=(device_ref,)
                    ),
                    device_id,
                )
                if reads and not switched_off(bot, "tasks.update"):
                    for field in ("prompt", "fallback_prompt"):
                        if field in args:
                            args[field] = f"{PROGRESS_NOTE}\n\n{args[field]}"
                if reads and reads.skills:
                    skill_note = await reads.skills.prompt()
                    sources.update(skill_note.references)
                    for field in ("prompt", "fallback_prompt"):
                        if field in args:
                            args[field] = f"{skill_note.content}\n\n{args[field]}"
            except ToolError:
                yield RunEvent("error", "The agent context is unavailable", {"code": "context"})
                await self._end(handle, Transition("failed", error_code="agent_context"))
                return
        if preface:
            # A continued agent session already has it; a fresh one (or the fallback) needs it.
            for field in ("fallback_prompt",) if saved is not None else ("prompt",):
                if field in args and isinstance(args[field], str):
                    args[field] = f"{preface}\n{args[field]}"
        if there is not None:
            # Said every time: a continued session may be about another device.
            where = (
                f"[Mantle] You are running on {device.name}. This message is about another "
                f"device, {there.name} (device_id {there.id}), and its files are not on this "
                "machine. Reach them with Mantle's device tools and that device_id. "
                "Do not look for the folder locally."
            )
            for field in ("prompt", "fallback_prompt"):
                if field in args:
                    args[field] = f"{where}\n\n{args[field]}"
        note = handle.run.checkpoint.get("mcp_completed")
        if isinstance(note, str):
            for field in ("prompt", "fallback_prompt"):
                if field in args:
                    args[field] = f"{args[field]}\n\n{note}"
                    if after := connector_note or resumed_note:
                        args[field] = f"{args[field]}\n{after}"
        initial = delta = None
        if briefed and self._prepare_briefs is not None:
            try:
                initial, delta = await self._prepare_briefs(
                    handle, prompt, saved.sent if saved is not None else None
                )
            except RunPromptUnavailable:
                yield RunEvent("error", "The agent context is unavailable", {"code": "context"})
                await self._end(handle, Transition("failed", error_code="agent_context"))
                return
            sources.update(initial.tainted_by)
            if delta is not None:
                args["brief"] = delta.text
                args["fallback_brief"] = initial.text
                sources.update(delta.tainted_by)
            else:
                args["brief"] = initial.text
        if self._background is not None and not scope:
            # After the briefs, so other tasks do not steer what is recalled for this one.
            # The agent's session does not hold what the built-in model said in its place.
            around = await self._background(ctx, handle.task, await self._stood_in(handle, saved))
            blocks = []
            for item in around:
                ref = (item.references or (f"task:{handle.task.id}",))[0]
                text = item.content
                if item.trust == "untrusted" and self._read_external is not None:
                    text = await outside(text, (*item.references, *item.external_sources))
                blocks.append(external_text(text, item.trust, ref))
            if blocks:
                sources.update(tainted_sources(around, f"run:{handle.run.id}"))
                block = "\n\n".join(blocks)
                for field in ("prompt", "fallback_prompt"):
                    if field in args:
                        args[field] = f"{block}\n\n{args[field]}"
        if handle.task.untrusted_handoff:
            sources.add(f"task:{handle.task.id}")
        sources.add(device_ref)
        provenance = origin("agent", f"run:{handle.run.id}", bot_id=bot.id)
        await self._save_sources(
            handle,
            sources,
            continuing_session=session,
            user_message=request_id if briefed else None,
        )
        # Compilation and embedding can outlive a grant. Consume a single-use
        # authorization only after the run has been fenced and the request is ready.
        if self._permissions is not None:
            try:
                latest = await self._permissions.device(
                    ToolContext(
                        ctx, bot, handle.task, handle.run, "untrusted", tainted_by=tuple(sources)
                    ),
                    device_id,
                    "agent.run",
                    {"agent": agent, "cwd": cwd, "task": str(handle.task.id), **scope},
                    f"Run {agent} in {cwd} on {device.name}{suffix}",
                )
                approval_use = latest.use
            except ToolError:
                yield RunEvent("error", "Agent launch denied by bot policy", {"code": "forbidden"})
                await self._end(handle, Transition("failed", error_code="agent_forbidden"))
                return
        enable_connectors = (
            self._agent_tools is not None
            and self._permissions is not None
            and self._questions is not None
            and not scope
            and not moved
            and not handle.task.has_device_job
            and {"acp", "call.v1"} <= device.features
            and in_placement(device_id, bot.home_device, bot.allowed_devices)
        )
        standing = (
            enable_connectors
            and not approval_use.explicit
            and bool(await self._access.use(ctx, device_id, "agent", cwd, bot.id, consume=False))
        )
        live_root = await self._access.use(ctx, device_id, "agent", cwd, bot.id, approval_use)
        if live_root is None:
            yield RunEvent(
                "error", "The agent folder is no longer authorized", {"code": "forbidden"}
            )
            await self._end(handle, Transition("failed", error_code="agent_access"))
            return
        args["allowed_root"] = live_root
        if self._permissions is not None:
            rights = self._permissions.admin(
                ToolContext(ctx, bot, handle.task, handle.run), device_id
            )
            if rights == "allow":
                args["admin"] = True
        updates: asyncio.Queue[Any] = asyncio.Queue()

        async def relay(level: str, message: str) -> None:
            await updates.put(message)

        async def call() -> InvokeOutcome:
            try:
                if enable_connectors and self._agent_tools:
                    try:
                        await self._agent_tools.attach_connectors(
                            ctx, device_id, handle.run, self._bridge, standing=standing
                        )
                        if resumed_entry:
                            await resumed_entry.verify()
                    except Exception:  # noqa: BLE001 - fixed failure on stale bindings.
                        return InvokeOutcome(
                            False, None, "state_conflict", "Agent context unavailable"
                        )
                if reads and self._agent_tools:
                    try:
                        await self._agent_tools.open_reads(reads)
                    except ToolError:
                        return InvokeOutcome(
                            False, None, "state_conflict", "Agent context unavailable"
                        )
                return await invoke_agent(
                    self._ledger,
                    install,
                    ctx,
                    device,
                    self._bridge,
                    args,
                    handle.run,
                    self._clock,
                    self._ids,
                    timeout_s=60.0 * limits.agent_minutes + 60,
                    on_log=relay,
                )
            except AgentMissing:
                return InvokeOutcome(False, None, "state_conflict", "Agent run is no longer active")
            finally:
                if reads and self._agent_tools:
                    self._agent_tools.close_reads(reads)
                if self._questions:
                    self._questions.close(ctx, handle.run, updates)
                await updates.put(_DONE)

        if self._questions:
            self._questions.open(ctx, handle.run, updates, long)
        job = asyncio.create_task(call())
        listener = asyncio.create_task(self._listen(handle, updates))
        opened = session
        asked = unasked = 0
        shown: set[object] = set()
        requests: set[str] = set()
        try:
            async for event in _events(updates, device_id):
                if isinstance(event, _Opened):
                    opened = event.session
                    continue
                if isinstance(event, _Told):
                    if job.done():
                        continue  # It just finished. The message starts a follow-up instead.
                    job.cancel()
                    with suppress(asyncio.CancelledError, DeviceOffline):
                        await job
                    stop, told = await self._told(handle)
                    kept: JsonObject = {**handle.run.checkpoint, _STEERED: [*told]}
                    kept["acp_active_version"] = bot.version
                    kept.pop("mcp_completed", None)
                    if opened is not None:
                        knows = initial.ids if initial is not None else frozenset()
                        if saved is not None and opened == saved.id and delta is not None:
                            knows = saved.sent | delta.ids
                        self._keep_session(
                            kept, opened, bot, place, None if initial is None else knows
                        )
                    await self._tasks.checkpoint(
                        ctx,
                        handle.run.id,
                        kept,
                        None,
                        fence=(handle.run, self._clock.now()),
                        tainted_by=sources,
                    )
                    yield RunEvent("steered", data={"stop": stop})
                    return
                if isinstance(event, ToolResult):
                    job.cancel()
                    with suppress(asyncio.CancelledError, DeviceOffline):
                        await job
                    if not event.ok:
                        yield RunEvent("error", UNAVAILABLE, {"code": "connector_unavailable"})
                        await self._end(
                            handle, Transition("failed", error_code="connector_unavailable")
                        )
                        return
                    question = (event.question or "")[:4000]
                    metadata: JsonObject = {"wait_on": event.wait_on}
                    if event.options:
                        metadata["options"] = [*event.options]
                    if event.approval_id:
                        metadata["approval_id"] = str(event.approval_id)
                        # The owner already has this card; the turn only stopped waiting for it.
                        metadata["shown"] = str(event.approval_id) in shown
                    await self._save_sources(
                        handle,
                        sources,
                        approval_id=event.approval_id,
                        mcp_pending=True,
                        pending_connector=event.pending_connector,
                        standing=standing,
                    )
                    yield RunEvent("question", question, metadata, "untrusted", provenance)
                    await self._end(handle, Transition("waiting", event.wait_on, question[:500]))
                    return
                if isinstance(event, str):
                    await self._access.close_agent_requests(
                        ctx, handle.run.id, self._clock.now(), request=event
                    )
                    continue
                if isinstance(event, _Permission):
                    # Agent output is untrusted, so every request it makes goes to the owner.
                    asked += 1
                    if asked - unasked > limits.agent_requests or event.request in requests:
                        yield RunEvent("error", "Invalid agent request", {"code": "forbidden"})
                        await self._end(handle, Transition("failed", error_code="agent_forbidden"))
                        return
                    requests.add(event.request)
                    question = event.question(agent, device.name)
                    expires = self._clock.now() + timedelta(minutes=15)
                    review = Review(
                        {
                            "class": "agent.elevate",
                            "operation": AGENT_PERMISSION,
                            "bot_version": bot.version,
                        },
                        question,
                        expires,
                        (device_ref,),
                    )
                    trusted = False
                    if self._permissions is not None:
                        try:
                            permission = await self._permissions.elevation(
                                ToolContext(
                                    ctx,
                                    bot,
                                    handle.task,
                                    handle.run,
                                    "untrusted",
                                    tainted_by=(device_ref,),
                                ),
                                device_id,
                                event.request,
                                event.kind,
                                question,
                                web=event.web(),
                            )
                        except ToolError:
                            yield RunEvent(
                                "error", "Agent request denied by policy", {"code": "forbidden"}
                            )
                            await self._end(
                                handle, Transition("failed", error_code="agent_forbidden")
                            )
                            return
                        review = replace(
                            permission.review, expires_at=min(expires, permission.review.expires_at)
                        )
                        trusted = permission.trusted
                    approval = await self._access.request(
                        ctx,
                        ApprovalDraft(
                            self._ids(),
                            device_id,
                            bot.id,
                            AGENT_PERMISSION,
                            cwd,
                            handle.task.id,
                            handle.run.id,
                            {
                                "request": event.request,
                                "fingerprint": event.request,
                                "agent": agent,
                                "kind": event.kind,
                                "device_name": device.name,
                                "lease_epoch": handle.run.lease_epoch,
                                **(
                                    {"web" if event.web() else "full_trust": True}
                                    if trusted
                                    else {}
                                ),
                            },
                            review,
                        ),
                        self._clock.now(),
                    )
                    if trusted:
                        # Kept on record like any other, but nobody is asked.
                        unasked += unasked < MAX_TRUSTED_REQUESTS
                        await self._access.decide(
                            ctx, approval.id, True, False, self._ids(), self._clock.now()
                        )
                        continue
                    yield RunEvent(
                        "question",
                        event.question(agent, device.name),
                        {"approval_id": str(approval.id), "live": True},
                        "untrusted",
                        provenance,
                    )
                    continue
                if isinstance(plan := event.data.get("plan"), dict):
                    await self._planned(handle, plan)
                if event.kind == "question":
                    shown.add(event.data.get("approval_id"))
                yield RunEvent(event.kind, event.text, event.data, "untrusted", provenance)
            outcome = await job
        except DeviceOffline:
            reason = f"{device.name} went offline"
            yield RunEvent("question", reason, {"wait_on": "device"}, "untrusted", device_source)
            await self._end(handle, Transition("waiting", "device", reason))
            return
        finally:
            listener.cancel()
            if self._questions:
                self._questions.close(ctx, handle.run, updates)
            if not job.done():
                job.cancel()
                with suppress(asyncio.CancelledError, DeviceOffline):
                    await job
            if asked:
                try:
                    await self._access.close_agent_requests(ctx, handle.run.id, self._clock.now())
                except Exception as failure:  # noqa: BLE001 - an open request expires with its card.
                    _LOGGER.warning("Closing agent requests failed (%s)", type(failure).__name__)
        if enable_connectors:
            last = await self._tasks.get_run(ctx, handle.run.id)
            if last and connector_in_progress(last):
                yield RunEvent("error", UNAVAILABLE, {"code": "connector_unavailable"})
                await self._end(handle, Transition("failed", error_code="connector_unavailable"))
                return
        if not outcome.ok:
            message = outcome.error or "The agent failed"
            yield RunEvent(
                "error",
                message,
                {"code": outcome.error_code or "agent_failed"},
                "untrusted",
                provenance,
            )
            await self._end(
                handle, Transition("failed", error_code="agent_failed", summary=message[:4000])
            )
            return
        data = outcome.data if isinstance(outcome.data, dict) else {}
        text = str(data.get("text") or "").strip() or "(The agent finished without a reply.)"
        session_id = data.get("session_id")
        if isinstance(session_id, str) and 0 < len(session_id) <= 1024:
            checkpoint: JsonObject = {**handle.run.checkpoint}
            checkpoint.pop(_STEERED, None)
            checkpoint.pop("mcp_completed", None)
            checkpoint.pop("acp_user_message", None)
            checkpoint.pop("acp_active_version", None)
            sent: frozenset[UUID] | None = None
            if initial is not None:
                if (
                    saved is not None
                    and delta is not None
                    and session_id == saved.id
                    and data.get("resumed") is True
                ):
                    sent = saved.sent | delta.ids
                    used = delta
                else:
                    sent = initial.ids
                    used = initial
                if used.report_use is not None:
                    await used.report_use(text)
            self._keep_session(checkpoint, session_id, bot, place, sent)
            with suppress(RunNotFound):
                await self._tasks.checkpoint(
                    ctx, handle.run.id, checkpoint, None, fence=(handle.run, self._clock.now())
                )
        said: JsonObject = {"model": f"acp:{agent}"}
        if changed := changed_files(device_id, data.get("files")):
            said.update({"files": [*changed], "total": True})
        yield RunEvent("message", text, said, "untrusted", provenance)
        await self._end(handle, Transition("done", summary=text[:4000]))
        yield RunEvent("done", data={"status": "done"})


async def _events(
    updates: "asyncio.Queue[Any]",
    device_id: UUID,
) -> AsyncIterator[RunEvent | _Permission | _Told | _Opened | str | ToolResult]:
    """Turn the device's agent updates into run events until the call ends."""
    while (raw := await updates.get()) is not _DONE:
        if isinstance(raw, (ToolResult, RunEvent, _Told)):
            yield raw
            continue
        try:
            update = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(update, dict):
            continue
        kind = update.get("acp")
        if kind == "session":
            session = update.get("id")
            if isinstance(session, str) and 0 < len(session) <= 1024:
                yield _Opened(session)
        elif kind == "text" and isinstance(update.get("text"), str):
            yield RunEvent("token", update["text"])
        elif kind == "thought" and isinstance(update.get("text"), str):
            yield RunEvent("reasoning", update["text"])
        elif kind == "tool":
            yield RunEvent(
                "tool_call", str(update.get("title", "tool")), {"status": update.get("status")}
            )
        elif kind == "file" and (changed := changed_files(device_id, [update])):
            yield RunEvent("progress", data={"files": [*changed], "total": True})
        elif kind == "permission_done":
            finished = update.get("request")
            if isinstance(finished, str) and _REQUEST_ID.fullmatch(finished):
                yield finished
        elif kind == "permission" and (request := _Permission.parse(update)) is not None:
            yield request
        elif kind == "plan" and isinstance(update.get("entries"), list):
            states = update.get("states")
            plan: JsonObject = {"titles": update["entries"], "states": states}
            yield RunEvent(
                "progress",
                "\n".join(str(e) for e in update["entries"]),
                {"plan": plan} if isinstance(states, list) else {},
            )


class RuntimeSelector:
    """Use the agent runtime for native bots and the external one for local agent bots."""

    def __init__(self, native: AgentRuntime, external: ExternalRuntime | None) -> None:
        self._native = native
        self._external = external

    def cancel(self, run_id: UUID) -> None:
        self._native.cancel(run_id)

    def execute(self, handle: RunHandle) -> AsyncGenerator[RunEvent, None]:
        if connector_in_progress(handle.run) or "connector_pending" in handle.run.checkpoint:
            # Switching executors cannot bypass native recovery guards.
            return self._native.execute(handle)
        if is_external(handle) and self._external is not None:
            return self._external.execute(handle, native=self._native)
        if handle.bot.runtime.get("kind") != "native":
            return self._native.wait_for_external(handle)
        return self._native.execute(handle)
