"""Assemble a first-turn brief and a bounded delta from one authorized snapshot."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from uuid import UUID

from mantle.context.protocol import CompileRequest, ContextBudgetExceeded, KnowledgeBoundary
from mantle.context.scoring import referenced_pieces
from mantle.context.service import ContextCompiler, TokenEstimator
from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.runtime.agent import RunHandle, RunPromptUnavailable
from mantle.runtime.external import AgentBrief
from mantle.substrate.bots_protocol import BotStore
from mantle.substrate.context_protocol import ContextTrace
from mantle.substrate.context_traces import PostgresContextTraceStore
from mantle.substrate.conversations_protocol import ConversationStore
from mantle.substrate.memory_protocol import Embedding
from mantle.trust.reader import QuarantinedReader

from .context_compilation import ContextCompilation
from .quarantine import allowed_preload, isolate_selected

_HEADER = "Context from Mantle\n"
_DELTA_TOKENS = 600


@dataclass(frozen=True, slots=True)
class AgentBriefs:
    compilation: ContextCompilation
    bots: BotStore
    conversations: ConversationStore
    traces: PostgresContextTraceStore
    clock: Clock
    embed: Callable[[TenantContext, str], Awaitable[Embedding | None]] | None

    reader: QuarantinedReader | None = None

    async def prepare(
        self, handle: RunHandle, query: str, sent: frozenset[UUID] | None
    ) -> tuple[AgentBrief, AgentBrief | None]:
        ctx, bot, task = handle.tenant, handle.bot, handle.task
        boundary = KnowledgeBoundary(ctx.user_id, bot.scope_id, tuple(bot.projects))
        scope = task.scope_id
        if task.conversation_id is not None:
            chat = await self.conversations.get(ctx, task.conversation_id)
            if chat is None or not boundary.proximity(chat.scope_id) or bot.id not in chat.bot_ids:
                raise RunPromptUnavailable
            scope = scope or chat.scope_id
        if scope is not None and not boundary.proximity(scope):
            raise RunPromptUnavailable
        embedding = await self.embed(ctx, query[:2000]) if self.embed and query.strip() else None
        instructions = "\n\n".join(
            part
            for part in (f"You are {bot.name} in Mantle.", handle.instructions, bot.instructions)
            if part
        )
        # No conversation parameter: the agent maintains its own ACP history.
        request = await self.compilation.prepare(
            ctx,
            bot,
            query=query,
            run_id=handle.run.id,
            instructions=instructions,
            window_tokens=8192,
            output_tokens=0,
            scope_id=scope,
            embedding=embedding,
            task_scope=scope if scope and scope.rsplit("/", 1)[-1].startswith("task:") else None,
        )
        current = await self.bots.get(ctx, bot.id)
        if current is None or current.status != "active" or current.version != bot.version:
            raise RunPromptUnavailable

        request = replace(request, wake=handle.wake)
        if self.reader:
            request = allowed_preload(request, current, handle.run.id, self.clock)
            full, change = self._pair(handle, request, sent)
            selected = set(full.ids)
            if change:
                selected.update(change.ids)
            # Never forward the raw preview to the agent. It only selects material
            # that fits the initial brief or the incremental context budget.
            request, _ = await isolate_selected(self.reader, ctx, request, selected)
        return self._pair(handle, request, sent)

    def _pair(
        self, handle: RunHandle, request: CompileRequest, sent: frozenset[UUID] | None
    ) -> tuple[AgentBrief, AgentBrief | None]:
        first = self._render(handle, replace(request, blocks=frozenset(("stable", "recalled"))))
        if sent is None:
            return first, None
        # After the compiler's 10% reserve this leaves 600 tokens, including the title.
        delta = self._render(
            handle,
            replace(
                request,
                blocks=frozenset(("recalled",)),
                exclude_ids=sent,
                window_tokens=667,
                tool_tokens=TokenEstimator().count(_HEADER),
            ),
        )
        if TokenEstimator().count(delta.text) > _DELTA_TOKENS:
            raise RunPromptUnavailable
        return first, delta

    def _render(self, handle: RunHandle, request: CompileRequest) -> AgentBrief:
        try:
            compiled = ContextCompiler(TokenEstimator()).compile(request)
        except ContextBudgetExceeded:
            raise RunPromptUnavailable from None
        text = (
            _HEADER + "\n".join(item.text for item in compiled.messages)
            if compiled.messages
            else ""
        )
        ids = frozenset(item.id for item in compiled.included)
        pieces = tuple(
            item
            for item in (*request.candidates, *request.profile)
            if item.id in ids and item.kind not in ("pin", "plugin", "message")
        )

        async def report(reply: str) -> None:
            ctx, run = handle.tenant, handle.run
            trace = ContextTrace(
                run.id, compiled.included, compiled.prefix_hash, compiled.tokens, self.clock.now()
            )
            if await self.traces.save(ctx, run, trace):
                await self.traces.mark_used(
                    ctx, run, referenced_pieces(pieces, reply), self.clock.now()
                )

        return AgentBrief(text, ids, compiled.tainted_by, report)
