"""Local agent bots: a bot whose answers come from a coding agent on one of the owner's
devices, driven through ACP (focus F-02).

The bot's ``runtime`` names the device, the agent and the working folder. Each run sends
the task (and, when the agent session continues, only what the user added since) as one
prompt turn, streams the agent's text into the chat and keeps the ACP session id in the
run checkpoint so the next turn continues the same session. Running the agent needs a
folder grant of class ``agent``; without one the bot asks the owner first.
"""

import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import suppress
from typing import Any
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.trust import RefId, origin
from mantle.substrate.device_access_protocol import (
    ApprovalDraft,
    ApprovalUse,
    DeviceAccessStore,
    InvalidPath,
    normal_path,
    operation_fingerprint,
)
from mantle.substrate.tasks_protocol import (
    RunNotFound,
    TaskConflict,
    TaskFilter,
    TaskNotFound,
    TaskStore,
    Transition,
)

from .agent import AgentRuntime, History, RunEvent, RunHandle, tainted_sources
from .devices import DeviceBridge, DeviceOffline, InvokeOutcome
from .model import Message
from .tasks import TaskService

AGENT_TIMEOUT_S = 3600.0
_SESSION = "acp_session"
_PENDING_SESSION = "acp_pending_session"
_DONE = object()


def is_external(handle: RunHandle) -> bool:
    return handle.bot.runtime.get("kind") == "acp"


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
    ) -> None:
        self._bridge = bridge
        self._access = access
        self._tasks = tasks
        self._service = service
        self._clock = clock
        self._ids = ids
        self._history = history

    async def _end(self, handle: RunHandle, change: Transition) -> None:
        with suppress(RunNotFound, TaskConflict, TaskNotFound):
            await self._service.move(handle.tenant, handle.task.id, change, lease=handle.run)

    async def _save_sources(
        self, handle: RunHandle, sources: set[RefId], *, continuing_session: str | None = None
    ) -> None:
        run = handle.run
        checkpoint = dict(run.checkpoint)
        checkpoint.pop(_PENDING_SESSION, None)
        if continuing_session is not None:
            checkpoint[_PENDING_SESSION] = continuing_session
        await self._tasks.checkpoint(
            handle.tenant,
            run.id,
            checkpoint,
            None,
            fence=(run, self._clock.now()),
            tainted_by=sources,
        )

    async def _session(self, handle: RunHandle) -> str | None:
        """The ACP session to continue: this task's, else the latest one of this bot in the
        same conversation, so a chat with a local agent keeps one agent session."""
        found = handle.run.checkpoint.get(_SESSION)
        if isinstance(found, str):
            return found
        ctx, task = handle.tenant, handle.task
        candidates = [task.id]
        if task.conversation_id is not None:
            others = await self._tasks.list_tasks(ctx, TaskFilter(bot_id=task.bot_id), limit=20)
            candidates += [
                other.id
                for other in others
                if other.id != task.id and other.conversation_id == task.conversation_id
            ]
        for task_id in candidates:
            for run in reversed(await self._tasks.runs(ctx, task_id)):
                earlier = run.checkpoint.get(_SESSION)
                if isinstance(earlier, str):
                    return earlier
        return None

    async def _prompt(self, handle: RunHandle, continuing: bool) -> tuple[str, set[RefId]]:
        task = handle.task
        turns = await self._history(handle.tenant, task)
        if continuing:
            # The agent remembers its session: send what the user said after its last reply.
            fresh: list[Message] = []
            for turn in reversed(turns):
                if turn.role == "assistant":
                    break
                if turn.role == "user":
                    fresh.append(turn)
            if fresh:
                return "\n\n".join(turn.content for turn in reversed(fresh)), tainted_sources(
                    fresh, f"run:{handle.run.id}"
                )
        recent = [t for t in turns[-12:] if t.role in ("user", "assistant")]
        sources = tainted_sources(recent, f"run:{handle.run.id}")
        source_message = task.created_by.get("message_id")
        if isinstance(source_message, str) and task.created_by.get("trust") != "trusted":
            sources.add(f"message:{source_message}")
        context = "\n".join(f"{'User' if t.role == 'user' else 'You'}: {t.content}" for t in recent)
        request = task.title if not task.description else f"{task.title}\n\n{task.description}"
        if context:
            return f"{request}\n\nRecent conversation:\n{context}", sources
        return request, sources

    async def execute(self, handle: RunHandle) -> AsyncGenerator[RunEvent, None]:
        ctx, bot = handle.tenant, handle.bot
        spec = bot.runtime
        try:
            device_id = UUID(str(spec.get("device_id")))
            cwd = normal_path(str(spec.get("cwd", "")))
            agent = str(spec.get("agent", ""))
        except (ValueError, InvalidPath):
            yield RunEvent("error", "This bot's agent settings are incomplete", {"code": "config"})
            await self._end(handle, Transition("failed", error_code="agent_config"))
            return
        device = next((d for d in await self._bridge.devices(ctx) if d.id == device_id), None)
        if device is None:
            yield RunEvent("error", "The bot's device is no longer enrolled", {"code": "device"})
            await self._end(handle, Transition("failed", error_code="device_missing"))
            return
        device_ref = f"device:{device_id}"
        device_source = origin("device", device_ref)
        if not device.online:
            reason = f"{device.name} is offline"
            await self._save_sources(handle, {device_ref})
            yield RunEvent("question", reason, {"wait_on": "device"}, "untrusted", device_source)
            await self._end(handle, Transition("waiting", "device", reason))
            return
        fingerprint = operation_fingerprint({"agent": agent, "cwd": cwd})
        root = await self._access.use(
            ctx,
            device_id,
            "agent",
            cwd,
            bot.id,
            ApprovalUse(handle.task.id, "agent.run", fingerprint),
        )
        if root is None:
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
                ),
                self._clock.now(),
            )
            question = f"May {bot.name} run the {agent} agent in {cwd} on {device.name}?"
            await self._save_sources(handle, {device_ref})
            yield RunEvent(
                "question",
                question,
                {"approval_id": str(approval.id), "wait_on": "approval"},
                "untrusted",
                device_source,
            )
            await self._end(handle, Transition("waiting", "approval", question[:500]))
            return
        session = await self._session(handle)
        prompt, sources = await self._prompt(handle, session is not None)
        args: dict[str, JsonValue] = {
            "agent": agent,
            "cwd": cwd,
            "allowed_root": root,
            "prompt": prompt,
            "timeout_s": AGENT_TIMEOUT_S,
        }
        if session is not None:
            args["session_id"] = session
            args["fallback_prompt"], additional = await self._prompt(handle, False)
            sources.update(additional)
        sources.add(device_ref)
        provenance = origin("agent", f"run:{handle.run.id}", bot_id=bot.id)
        await self._save_sources(handle, sources, continuing_session=session)
        updates: asyncio.Queue[Any] = asyncio.Queue()

        async def relay(level: str, message: str) -> None:
            await updates.put(message)

        async def call() -> InvokeOutcome:
            try:
                return await self._bridge.invoke(
                    ctx,
                    device_id,
                    "agent.run",
                    args,
                    run_id=handle.run.id,
                    timeout_s=AGENT_TIMEOUT_S + 60,
                    on_log=relay,
                    lease_epoch=handle.run.lease_epoch,
                )
            finally:
                await updates.put(_DONE)

        job = asyncio.create_task(call())
        try:
            async for event in _events(updates):
                yield RunEvent(event.kind, event.text, event.data, "untrusted", provenance)
            outcome = await job
        except DeviceOffline:
            reason = f"{device.name} went offline"
            yield RunEvent("question", reason, {"wait_on": "device"}, "untrusted", device_source)
            await self._end(handle, Transition("waiting", "device", reason))
            return
        finally:
            if not job.done():
                job.cancel()
                with suppress(asyncio.CancelledError, DeviceOffline):
                    await job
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
        if isinstance(session_id, str):
            checkpoint: JsonObject = {**handle.run.checkpoint, _SESSION: session_id}
            checkpoint.pop(_PENDING_SESSION, None)
            with suppress(RunNotFound):
                await self._tasks.checkpoint(
                    ctx, handle.run.id, checkpoint, None, fence=(handle.run, self._clock.now())
                )
        yield RunEvent("message", text, {"model": f"acp:{agent}"}, "untrusted", provenance)
        await self._end(handle, Transition("done", summary=text[:4000]))
        yield RunEvent("done", data={"status": "done"})


async def _events(updates: "asyncio.Queue[Any]") -> AsyncIterator[RunEvent]:
    """Turn the device's agent updates into run events until the call ends."""
    while (raw := await updates.get()) is not _DONE:
        try:
            update = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(update, dict):
            continue
        kind = update.get("acp")
        if kind == "text" and isinstance(update.get("text"), str):
            yield RunEvent("token", update["text"])
        elif kind == "thought" and isinstance(update.get("text"), str):
            yield RunEvent("reasoning", update["text"])
        elif kind == "tool":
            yield RunEvent(
                "tool_call", str(update.get("title", "tool")), {"status": update.get("status")}
            )
        elif kind == "plan" and isinstance(update.get("entries"), list):
            yield RunEvent("progress", "\n".join(str(e) for e in update["entries"]))


class RuntimeSelector:
    """Use the agent runtime for native bots and the external one for local agent bots."""

    def __init__(self, native: AgentRuntime, external: ExternalRuntime | None) -> None:
        self._native = native
        self._external = external

    def cancel(self, run_id: UUID) -> None:
        self._native.cancel(run_id)

    def execute(self, handle: RunHandle) -> AsyncGenerator[RunEvent, None]:
        if self._external is not None and is_external(handle):
            return self._external.execute(handle)
        return self._native.execute(handle)
