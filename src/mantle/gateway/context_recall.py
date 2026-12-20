"""Implement the explicit M3 recall tool over the same scoped retrieval as compilation."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from datetime import datetime
from typing import cast

from pydantic import JsonValue

from mantle.context.protocol import KnowledgeBoundary
from mantle.context.scoring import mmr, rank_candidates
from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.runtime.tools import ToolContext, ToolError, ToolResult
from mantle.substrate.bots_protocol import BotStore
from mantle.substrate.context_protocol import (
    ContextKind,
    ContextPiece,
    ContextSearch,
    ContextSource,
    RecallSelection,
)
from mantle.substrate.memory_protocol import Embedding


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
    ) -> None:
        self._source = source
        self._bots = bots
        self._clock = clock
        self._embed = embed

    async def refresh(
        self, tenant: TenantContext, boundary: KnowledgeBoundary, selection: RecallSelection
    ) -> RecallSelection:
        memories = tuple(piece.id for piece in selection.pieces if piece.kind != "episode")
        episodes = tuple(piece.id for piece in selection.pieces if piece.kind == "episode")
        current = await self._source.visible_pieces(
            tenant,
            memories,
            episodes,
            self._clock.now(),
            include_archived=selection.include_archived,
        )
        by_source = {piece.source: piece for piece in current}
        return replace(
            selection,
            pieces=tuple(
                piece
                for piece in selection.pieces
                if boundary.proximity(piece.scope_id)
                and (selection.explicit_scope or boundary.allows_default_memory(piece.scope_id))
                and by_source.get(piece.source)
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
        boundary = KnowledgeBoundary(
            tenant.user_id, bot.scope_id, tuple(bot.projects), memory_roots=call.memory_roots
        )
        personal = f"user:{tenant.user_id}"
        roots = boundary.roots() if call.memory_roots is None else call.memory_roots
        include_personal = True
        scope = args.get("scope")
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
        candidates = await self._source.candidates(
            tenant,
            ContextSearch(
                roots,
                query,
                now,
                vector,
                include_personal,
                args.get("include_archived") is True,
                kinds,
                since,
                until,
            ),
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
            )
        )
