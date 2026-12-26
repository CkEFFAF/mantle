"""Implement the explicit M3 recall tool over the same scoped retrieval as compilation."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from datetime import datetime
from typing import cast
from uuid import UUID

from pydantic import JsonValue

from mantle.context.protocol import KnowledgeBoundary
from mantle.context.scoring import mmr, rank_candidates
from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.runtime.permissions import ActionRequest, evaluate
from mantle.runtime.tools import ToolContext, ToolError, ToolResult
from mantle.substrate.bots_protocol import Bot, BotStore
from mantle.substrate.context_protocol import (
    SENSITIVE_NOTICE,
    ContextKind,
    ContextPiece,
    ContextSearch,
    ContextSource,
    RecallSelection,
)
from mantle.substrate.memory_grants_protocol import MemoryGrantStore
from mantle.substrate.memory_protocol import Embedding

from .shared_memory_read import SharedMemoryReads


async def pending_sensitive(
    source: ContextSource,
    grants: MemoryGrantStore | None,
    ctx: TenantContext,
    bot: Bot,
    boundary: KnowledgeBoundary,
    search: ContextSearch,
    *,
    pins: tuple[UUID, ...] = (),
    profiles: bool = False,
    explicit: bool = False,
) -> bool:
    """One anonymous hint per turn. Approval IDs and candidate metadata stay server-side."""
    if search.bot_id != bot.id:
        return False
    rows = await source.sensitive(ctx, search, pins, profiles=profiles)
    ids = tuple(
        dict.fromkeys(
            key
            for key, scope in rows
            if boundary.proximity(scope)
            and (explicit or boundary.allows_default_memory(scope))
            and evaluate(
                bot, ActionRequest(bot.id, search.run_id, "read", scope), search.now
            ).result
            == "allow"
        )
    )[:32]
    if not ids:
        return False
    if grants is not None and search.run_id is not None:
        await grants.request(ctx, bot.id, search.run_id, ids, search.now)
    return True


def _when(value: JsonValue) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
        if parsed.utcoffset() is None:
            raise ValueError
    except ValueError:
        raise ToolError("Recall dates must include a time zone") from None
    return parsed


def recall_excerpt(item: ContextPiece) -> str:
    return item.text[:1500]


def render_recall(selection: RecallSelection) -> ToolResult:
    lines = [f"- [{item.kind}] {recall_excerpt(item)} (id {item.id})" for item in selection.pieces]
    if selection.sensitive_pending:
        lines.append(SENSITIVE_NOTICE)
    sources = tuple(item.source for item in selection.pieces if item.trust == "untrusted")
    return ToolResult(
        "\n".join(lines) or "Nothing relevant is remembered.",
        trust="untrusted" if sources else "internal",
        references=sources,
        recall=selection,
    )


class ContextRecall:
    def __init__(
        self,
        source: ContextSource,
        bots: BotStore,
        clock: Clock,
        embed: Callable[[TenantContext, str], Awaitable[Embedding | None]] | None = None,
        *,
        grants: MemoryGrantStore | None = None,
        shared_memory: SharedMemoryReads | None = None,
    ) -> None:
        self._source = source
        self._bots = bots
        self._clock = clock
        self._embed = embed
        self._grants = grants
        self._shared_memory = shared_memory

    async def legacy_pending(
        self, call: ToolContext, query: str, embedding: Embedding | None
    ) -> bool:
        bot = call.bot
        boundary = KnowledgeBoundary(
            call.tenant.user_id, bot.scope_id, tuple(bot.projects), memory_roots=call.memory_roots
        )
        roots = boundary.roots() if call.memory_roots is None else call.memory_roots
        search = ContextSearch(
            roots, query, self._clock.now(), embedding, bot_id=bot.id, run_id=call.run.id
        )
        return await pending_sensitive(
            self._source, self._grants, call.tenant, bot, boundary, search
        )

    async def legacy_visible(self, call: ToolContext, selection: RecallSelection) -> bool:
        if selection.bot_id != call.bot.id or selection.run_id != call.run.id:
            return False
        bot = await self._bots.get(call.tenant, call.bot.id)
        if (
            bot is None
            or bot.status != "active"
            or bot.version != call.bot.version
            or "memory.recall" not in bot.tools
        ):
            return False
        shared = (
            await self._shared_memory.bind(replace(call, bot=bot))
            if self._shared_memory is not None and not selection.explicit_scope
            else None
        )
        boundary = KnowledgeBoundary(
            call.tenant.user_id,
            bot.scope_id,
            tuple(bot.projects),
            memory_roots=call.memory_roots,
            shared_memory_root=shared.root if shared else None,
        )
        current = await self.refresh(call.tenant, boundary, selection)
        return current.pieces == selection.pieces

    async def refresh(
        self, tenant: TenantContext, boundary: KnowledgeBoundary, selection: RecallSelection
    ) -> RecallSelection:
        if selection.bot_id is None:
            return replace(selection, pieces=(), sensitive_pending=False)
        memories = tuple(piece.id for piece in selection.pieces if piece.kind != "episode")
        episodes = tuple(piece.id for piece in selection.pieces if piece.kind == "episode")
        current = await self._source.visible_pieces(
            tenant,
            memories,
            episodes,
            self._clock.now(),
            include_archived=selection.include_archived,
            bot_id=selection.bot_id,
            run_id=selection.run_id,
        )
        root = boundary.shared_memory_root
        if root is not None and self._shared_memory is not None and not selection.explicit_scope:
            ids = tuple(
                piece.id
                for piece in selection.pieces
                if piece.scope_id == root and piece.kind != "episode"
            )
            if ids:
                shared_tenant = await self._shared_memory.tenant(tenant.user_id, root)
                if shared_tenant is not None:
                    current += await self._source.visible_pieces(
                        shared_tenant,
                        ids,
                        (),
                        self._clock.now(),
                        include_archived=selection.include_archived,
                        bot_id=selection.bot_id,
                        run_id=selection.run_id,
                        exact_memory_scope=root,
                    )
        by_source = {piece.source: piece for piece in current}
        return replace(
            selection,
            pieces=tuple(
                piece
                for piece in selection.pieces
                if boundary.memory_proximity(piece.scope_id)
                and (selection.explicit_scope or boundary.allows_default_memory(piece.scope_id))
                and (now := by_source.get(piece.source)) is not None
                # Being confirmed again moves its date and changes nothing it says.
                and replace(now, at=piece.at)
                == replace(piece, text_rank=None, vector_rank=None, similarity=None)
            ),
        )

    async def __call__(self, call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        query = str(args["query"])
        if not query.strip():
            raise ToolError("A recall query is required")
        tenant = call.tenant
        bot = await self._bots.get(tenant, call.bot.id)
        if bot is None:
            raise ToolError("The bot is unavailable")
        if "memory.recall" not in bot.tools:
            raise ToolError("The bot does not have this recall tool")
        scope = args.get("scope")
        shared = (
            await self._shared_memory.bind(replace(call, bot=bot))
            if self._shared_memory is not None and scope is None
            else None
        )
        boundary = KnowledgeBoundary(
            tenant.user_id,
            bot.scope_id,
            tuple(bot.projects),
            memory_roots=call.memory_roots,
            shared_memory_root=shared.root if shared else None,
        )
        personal = f"user:{tenant.user_id}"
        roots = boundary.roots() if call.memory_roots is None else call.memory_roots
        include_personal = True
        if isinstance(scope, str):
            if not boundary.proximity(scope):
                raise ToolError("The bot cannot read that scope")
            roots, include_personal = (() if scope == personal else (scope,)), scope == personal
        since, until = _when(args.get("since")), _when(args.get("until"))
        if since is not None and until is not None and since >= until:
            raise ToolError("The recall time range is empty")
        kinds = tuple(cast(list[ContextKind], args.get("kinds", [])))
        vector = None if self._embed is None else await self._embed(tenant, query)
        now = self._clock.now()
        search = ContextSearch(
            roots,
            query,
            now,
            vector,
            include_personal,
            args.get("include_archived") is True,
            kinds,
            since,
            until,
            bot_id=bot.id,
            run_id=call.run.id,
        )
        candidates = await self._source.candidates(tenant, search)
        if shared is not None:
            candidates += await shared.candidates(self._source, search)
        pending = await pending_sensitive(
            self._source,
            self._grants,
            tenant,
            bot,
            boundary,
            search,
            explicit=isinstance(scope, str),
        )
        if isinstance(scope, str):
            candidates = tuple(
                c
                for c in candidates
                if c.scope_id == scope or (scope != personal and c.scope_id.startswith(scope + "/"))
            )
        else:
            candidates = tuple(c for c in candidates if boundary.allows_default_memory(c.scope_id))
        ranked = mmr(rank_candidates(query, candidates, boundary, now, explicit=True))
        limit = int(cast(int, args.get("limit", 5)))
        return render_recall(
            RecallSelection(
                tuple(row.piece for row in ranked[:limit]),
                args.get("include_archived") is True,
                explicit_scope=isinstance(scope, str),
                bot_id=bot.id,
                run_id=call.run.id,
                sensitive_pending=pending,
            )
        )
