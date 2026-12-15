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
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel, external_text
from mantle.substrate.bots_protocol import BotStore
from mantle.substrate.conversations_protocol import ConversationStore
from mantle.substrate.device_access_protocol import DeviceAccessStore
from mantle.substrate.tasks_protocol import Run, TaskStore, owns_run_lease

from .agent import ReadExternal
from .supervisor import RunTransaction
from .tool_permissions import ToolPermissions
from .tools import ToolContext, ToolError, ToolRegistry, check_arguments

AGENT_TOOLS = (
    "memory.recall",
    "memory.remember",
    "records.query",
    "experiments.list",
    "experiments.get",
)
MAX_CONTENT = 65_536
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
    ) -> None:
        self._access = access
        self._registry = registry
        self._tasks = tasks
        self._bots = bots
        self._clock = clock
        self._transaction = transaction
        self._conversations = conversations
        self._permissions = permissions
        self._read_external = read_external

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

    def catalog(self) -> list[dict[str, JsonValue]]:
        """The tools an agent may call, as MCP tool definitions."""
        found: list[dict[str, JsonValue]] = []
        for name in AGENT_TOOLS:
            tool = self._registry.get(name)
            if tool is not None:
                found.append(
                    {"name": name, "description": tool.description, "inputSchema": tool.parameters}
                )
        return found

    async def call(
        self,
        ctx: TenantContext,
        device_id: UUID,
        run_id: UUID,
        epoch: int,
        name: str,
        args: Mapping[str, JsonValue],
    ) -> CallOutcome:
        run = await self._tasks.get_run(ctx, run_id)
        if run is None or run.lease_epoch != epoch or run.status != "running":
            return refused("The operation is no longer running")
        bot = await self._bots.get(ctx, run.bot_id)
        task = await self._tasks.get(ctx, run.task_id)
        if (
            bot is None
            or bot.status != "active"
            or run.checkpoint.get("acp_active_version", bot.version) != bot.version
            or task is None
            or task.bot_id != bot.id
            or not owns_run_lease(run, run, self._clock.now())
            or bot.runtime.get("kind") != "acp"
            or str(bot.runtime.get("device_id")) != str(device_id)
        ):
            return refused("The operation is no longer running")
        if name == "mantle.tools":
            return CallOutcome(True, _json(self.catalog()))
        if name == PERMISSION_TOOL:
            return await self._permission(ctx, run, args.get("request"), device_id, bot.version)
        tool = self._registry.get(name) if name in AGENT_TOOLS else None
        if tool is None:
            return refused("This tool is not available to agents")
        if problem := check_arguments(tool.parameters, dict(args)):
            return refused(problem)
        context = ToolContext(ctx, bot, task, run, trust="untrusted")
        try:
            async with asyncio.timeout(tool.timeout_s):
                if self._permissions is not None:
                    await self._permissions.before(context, tool, args, interactive=False)
                if name == "memory.remember":
                    async with self._transaction(ctx) as work:
                        locked = await self._bots.get(ctx, bot.id, work=work)
                        if locked is None or locked.version != bot.version:
                            raise ToolError("The bot permissions have changed")
                        if not await self._tasks.check_lease(
                            ctx, run, self._clock.now(), work=work
                        ):
                            raise ToolError("The operation is no longer running")
                        write_context = await self._remember_context(
                            replace(context, work=work), args
                        )
                        result = await tool.handler(write_context, args)
                        # The lease can expire while the write is waiting for other locks.
                        if not await self._tasks.check_lease(
                            ctx, run, self._clock.now(), work=work
                        ):
                            raise ToolError("The operation is no longer running")
                else:
                    result = await tool.handler(context, args)
                if self._read_external and result.trust == "untrusted" and result.question is None:
                    content = await self._read_external(
                        ctx,
                        result.content,
                        result.isolation_sources(),
                        "Extract facts relevant to the requested tool operation.",
                    )
                    result = replace(result, content=content)
        except ToolError as error:
            return refused(str(error)[:4096] or "The tool failed")
        except TimeoutError:
            return refused("The tool timed out")
        latest = await self._bots.get(ctx, bot.id)
        if latest is None or latest.version != bot.version:
            return refused("The bot permissions have changed")
        current = await self._tasks.get_run(ctx, run_id)
        if not owns_run_lease(current, run, self._clock.now()):
            return refused("The operation is no longer running")
        if result.question is not None:
            return refused("This tool needs the owner; ask in the chat instead")
        return (
            CallOutcome(True, _render(result.content, result.trust, name))
            if result.ok
            else refused(result.content[:4096] or "The tool failed")
        )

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
