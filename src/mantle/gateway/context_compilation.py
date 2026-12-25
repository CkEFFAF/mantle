"""Assemble a context request using only the selected bot's tenant-visible data."""

import json
from dataclasses import asdict
from datetime import datetime
from urllib.parse import urlsplit
from uuid import UUID

from mantle.context.protocol import CompileRequest, KnowledgeBoundary
from mantle.context.service import TokenEstimator
from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.core.trust import RefId, TrustLevel, content_trust, external_sources
from mantle.runtime.followups import lineage_messages
from mantle.runtime.group_chat import chat_background
from mantle.runtime.memory_defaults import read_roots
from mantle.runtime.model import ToolDef
from mantle.substrate.bots_protocol import Bot, BotStore, with_style
from mantle.substrate.context_protocol import ContextPiece, ContextSearch, ContextSource
from mantle.substrate.conversations_protocol import Conversation, ConversationStore
from mantle.substrate.learning_protocol import LearningStore
from mantle.substrate.memory_grants_protocol import MemoryGrantStore
from mantle.substrate.memory_protocol import Embedding, MemoryItem, MemoryNotFound, MemoryStore
from mantle.substrate.records_protocol import RecordStore
from mantle.substrate.refs_protocol import Ref, RefNotFound, RefStore
from mantle.substrate.scopes_protocol import ScopeStore
from mantle.substrate.tasks_protocol import Task
from mantle.substrate.workspaces_protocol import WorkspaceStore

from .context_recall import pending_sensitive
from .learning_context import learning_known
from .research_context import ResearchSources, research_pieces

_RECENT_MESSAGES = 32


def bot_instructions(bot: Bot, role_instructions: str) -> str:
    rules = (
        "Use tools to read and write the user's records and memory. Ask the user with "
        "ask_user when you need a decision. Call several tools in one answer when none of them "
        "needs another's result. Before you hand work in, compare it with every point the user "
        "asked for; do not leave one out without asking first."
    )
    return "\n\n".join(
        part
        for part in (
            f"You are {bot.name}, a bot in Mantle.",
            role_instructions,
            with_style(bot, bot.instructions),
            rules,
        )
        if part
    )


def tool_token_cost(estimator: TokenEstimator, tools: tuple[ToolDef, ...]) -> int:
    if not tools:
        return 0
    return estimator.count(json.dumps([asdict(tool) for tool in tools], ensure_ascii=False))


def _memory_piece(item: MemoryItem, ctx: TenantContext) -> ContextPiece:
    trust = content_trust(item.trust, item.provenance, reader=ctx.user_id)
    return ContextPiece(
        item.id,
        item.scope_id,
        item.kind,
        item.content,
        f"memory:{item.id}",
        trust,
        item.updated_at,
        tier="tentative" if trust == "untrusted" else item.tier,
        valid_until=item.valid_until,
        external_sources=external_sources(item.provenance),
    )


class ContextCompilation:
    def __init__(
        self,
        *,
        source: ContextSource,
        conversations: ConversationStore,
        memory: MemoryStore,
        refs: RefStore,
        records: RecordStore,
        scopes: ScopeStore,
        clock: Clock,
        workspaces: WorkspaceStore | None = None,
        learning: LearningStore | None = None,
        grants: MemoryGrantStore | None = None,
        research: ResearchSources | None = None,
        bots: BotStore | None = None,
    ) -> None:
        self._source = source
        self._conversations = conversations
        self._memory = memory
        self._refs = refs
        self._records = records
        self._scopes = scopes
        self._clock = clock
        self._workspaces = workspaces
        self._learning = learning
        self._grants = grants
        self._research = research
        self._bots = bots

    async def prepare(
        self,
        ctx: TenantContext,
        bot: Bot,
        *,
        query: str,
        instructions: str,
        window_tokens: int,
        output_tokens: int,
        tool_tokens: int = 0,
        conversation: Conversation | None = None,
        scope_id: str | None = None,
        task_scope: str | None = None,
        task_id: UUID | None = None,
        line: tuple[Task, ...] = (),
        run_id: UUID | None = None,
        before_message: UUID | None = None,
        before_at: datetime | None = None,
        query_trust: TrustLevel = "trusted",
        query_source: RefId = "message:current",
        embedding: Embedding | None = None,
        include_learning: bool = False,
    ) -> CompileRequest:
        now = self._clock.now()
        personal = f"user:{ctx.user_id}"
        selected = conversation.scope_id if conversation is not None else scope_id or task_scope
        settings = (
            await self._workspaces.settings_for_bot(ctx, bot.id, selected)
            if self._workspaces is not None
            else {}
        )
        roots = read_roots(ctx, bot, settings)
        boundary = KnowledgeBoundary(
            ctx.user_id, bot.scope_id, tuple(bot.projects), task_scope, roots
        )
        scope = (scope_id or bot.scope_id) if conversation is None else conversation.scope_id
        profiles: tuple[ContextPiece, ...] = ()
        try:
            profile_items = await self._memory.list_items(
                ctx,
                personal,
                kinds=("profile", "preference"),
                limit=30,
                bot_id=bot.id,
                run_id=run_id,
            )
            profiles = tuple(_memory_piece(item, ctx) for item in profile_items)
        except MemoryNotFound:
            pass
        pinned_scopes = dict.fromkeys((bot.scope_id, scope, personal))
        if task_scope is not None:
            pinned_scopes[task_scope] = None
        pins, memory_pins = await self._pins(ctx, boundary, tuple(pinned_scopes), bot.id, run_id)
        earlier: tuple[ContextPiece, ...] = ()
        recent: tuple[ContextPiece, ...] = ()
        if conversation is not None and boundary.proximity(conversation.scope_id):
            earlier, recent = await self._history(
                ctx, conversation, before_at or now, task_id, line, before_message, bot.id, run_id
            )
            if task_id is not None and self._bots is not None:
                background = await chat_background(
                    self._conversations,
                    self._bots,
                    ctx,
                    conversation_id=conversation.id,
                    task_id=task_id,
                    reader=bot.id,
                    window_tokens=window_tokens,
                    before=before_message,
                    skip={piece.id for piece in recent},
                    related={task.id for task in line},
                )
                # First, so a small window drops these before the task's own turns.
                recent = (
                    *(
                        ContextPiece(
                            item.id,
                            conversation.scope_id,
                            "message",
                            item.text,
                            f"message:{item.id}",
                            item.trust,
                            item.at,
                            external_sources=item.external_sources,
                        )
                        for item in background
                    ),
                    *recent,
                )
        search = ContextSearch(
            boundary.roots() if roots is None else roots,
            query[:2000],
            now,
            embedding,
            bot_id=bot.id,
            run_id=run_id,
            automatic=True,
        )
        candidates = await self._source.candidates(ctx, search)
        pending = await pending_sensitive(
            self._source,
            self._grants,
            ctx,
            bot,
            boundary,
            search,
            pins=memory_pins,
            profiles=True,
        )
        candidates = tuple(c for c in candidates if boundary.allows_default_memory(c.scope_id))
        if (
            include_learning
            and conversation is not None
            and self._learning is not None
            and self._workspaces is not None
        ):
            candidates += await learning_known(
                self._learning,
                self._workspaces,
                self._scopes,
                ctx,
                bot,
                conversation,
                boundary,
                query[:2000],
                query_trust,
                now,
                run_id=run_id,
            )
        onboarding: tuple[ContextPiece, ...] = ()
        if self._research is not None and conversation is not None:
            onboarding = await research_pieces(self._research, ctx, bot, conversation, now)
        return CompileRequest(
            boundary=boundary,
            onboarding=onboarding,
            now=now,
            instructions=instructions,
            query=query,
            window_tokens=window_tokens,
            output_tokens=output_tokens,
            tool_tokens=tool_tokens,
            query_trust=query_trust,
            query_source=query_source,
            profile=profiles,
            pins=pins,
            candidates=candidates,
            earlier=earlier,
            recent=recent,
            sensitive_pending=pending,
        )

    async def _pins(
        self,
        ctx: TenantContext,
        boundary: KnowledgeBoundary,
        scopes: tuple[str, ...],
        bot_id: UUID,
        run_id: UUID | None,
    ) -> tuple[tuple[ContextPiece, ...], tuple[UUID, ...]]:
        pins = []
        memory_pins: list[UUID] = []
        for scope in scopes:
            if not boundary.proximity(scope):
                continue
            try:
                entries = await self._refs.pins(ctx, scope)
            except RefNotFound:
                continue
            for pin in entries:
                ref = pin.ref
                if not boundary.proximity(ref.scope_id):
                    continue
                piece = await self._pin_target(ctx, ref, bot_id, run_id, memory_pins)
                if piece is not None and boundary.proximity(piece.scope_id):
                    if ref.kind == "memory" and not boundary.allows_default_memory(piece.scope_id):
                        continue
                    pins.append(piece)
        return tuple(pins), tuple(memory_pins)

    async def _pin_target(
        self,
        ctx: TenantContext,
        ref: Ref,
        bot_id: UUID,
        run_id: UUID | None,
        memory_pins: list[UUID],
    ) -> ContextPiece | None:
        source = f"ref:{ref.id}"
        if ref.kind == "scope":
            scope = await self._scopes.get(ctx, ref.target_id)
            if scope is None or scope.status != "active":
                return None
            return ContextPiece(
                ref.id,
                scope.id,
                "pin",
                scope.title or scope.id,
                source,
                "untrusted",
                scope.updated_at,
            )
        if ref.kind == "url":
            try:
                parsed = urlsplit(ref.target_id)
            except ValueError:
                return None
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                return None
            return ContextPiece(
                ref.id,
                ref.scope_id,
                "pin",
                ref.target_id,
                source,
                "untrusted",
                ref.created_at,
                external_sources=("web:source",),
            )
        try:
            target_id = UUID(ref.target_id)
        except ValueError:
            return None
        if ref.kind == "memory":
            memory_pins.append(target_id)
            item = await self._memory.get(ctx, target_id, bot_id=bot_id, run_id=run_id)
            if item is None or item.status != "active" or item.kind == "knowledge":
                return None
            scope = await self._scopes.get(ctx, item.scope_id)
            return None if scope is None or scope.status != "active" else _memory_piece(item, ctx)
        record = await self._records.get(ctx, target_id)
        if record is None:
            return None
        scope = await self._scopes.get(ctx, record.scope_id)
        if scope is None or scope.status != "active":
            return None
        body = json.dumps(record.body, ensure_ascii=False, sort_keys=True)
        trust = content_trust(record.trust, record.provenance, reader=ctx.user_id)
        return ContextPiece(
            record.id,
            record.scope_id,
            "pin",
            f"{record.title}\n{body}",
            f"record:{record.id}",
            trust,
            record.updated_at,
            external_sources=external_sources(record.provenance),
        )

    async def _history(
        self,
        ctx: TenantContext,
        conversation: Conversation,
        cutoff: datetime,
        task_id: UUID | None,
        line: tuple[Task, ...],
        before_message: UUID | None,
        bot_id: UUID,
        run_id: UUID | None,
    ) -> tuple[tuple[ContextPiece, ...], tuple[ContextPiece, ...]]:
        messages = await self._conversations.messages(
            ctx, conversation.id, limit=_RECENT_MESSAGES, task_id=task_id, before=before_message
        )
        # What was said in the finished tasks this one follows up comes first (0015 §3.4).
        messages = [
            *await lineage_messages(
                self._conversations,
                ctx,
                line,
                limit=_RECENT_MESSAGES - len(messages),
                before=before_message,
            ),
            *messages,
        ]
        recent = tuple(
            ContextPiece(
                msg.id,
                conversation.scope_id,
                "message",
                msg.text,
                f"message:{msg.id}",
                msg.trust_for(ctx.user_id),
                msg.created_at,
                role="user" if msg.author_kind == "user" else "assistant",
                external_sources=external_sources(msg.provenance),
            )
            for msg in messages
            if msg.status == "complete" and msg.text and msg.author_kind != "system"
        )
        earlier = await self._source.earlier(
            ctx,
            conversation.id,
            cutoff,
            task_id=task_id,
            also_tasks=tuple(task.id for task in line),
            bot_id=bot_id,
            run_id=run_id,
        )
        return earlier, recent
