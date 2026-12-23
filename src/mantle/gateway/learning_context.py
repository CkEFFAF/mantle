"""Optional learning.known context for the owner's learning coach (m31 §4.13)."""

import re
from collections.abc import Awaitable, Callable
from datetime import datetime
from uuid import UUID

from mantle.context.protocol import KnowledgeBoundary
from mantle.context.sensitivity import classify
from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel
from mantle.learning.known import RELATIONS
from mantle.runtime.memory_defaults import read_roots
from mantle.runtime.permissions import ActionRequest, evaluate
from mantle.runtime.tools import ToolContext
from mantle.substrate.bots_protocol import Bot, bot_scope
from mantle.substrate.context_protocol import ContextPiece
from mantle.substrate.conversations_protocol import Conversation, ConversationStore
from mantle.substrate.learning_protocol import LearningStore
from mantle.substrate.scopes_protocol import ScopeStore
from mantle.substrate.workspaces_protocol import WorkspaceStore

_WORD = r"[a-z0-9_]"


def _mentioned(term: str, query: str) -> bool:
    # "AI" in "train" is not a mention. Adjacent Chinese words are common.
    name = term.strip().casefold()
    if not name:
        return False
    start = rf"(?<!{_WORD})" if re.fullmatch(_WORD, name[0]) else ""
    end = rf"(?!{_WORD})" if re.fullmatch(_WORD, name[-1]) else ""
    return re.search(start + re.escape(name) + end, query.casefold()) is not None


async def learning_known(
    store: LearningStore,
    workspaces: WorkspaceStore,
    scopes: ScopeStore,
    ctx: TenantContext,
    bot: Bot,
    chat: Conversation,
    boundary: KnowledgeBoundary,
    query: str,
    trust: TrustLevel,
    now: datetime,
    run_id: UUID | None = None,
    *,
    space_id: UUID | None = None,
    exact: bool = False,
) -> tuple[ContextPiece, ...]:
    """No implicit expansion to other bots, spaces, tasks, or shared conversations."""
    hub = f"user:{ctx.user_id}/domain:learning/project:hub"
    if (
        trust != "trusted"
        or not query.strip()
        or bot.slug != "study-coach"
        or bot.scope_id != bot_scope(ctx.user_id, bot.slug)
        or hub not in bot.projects
        or not boundary.allows_default_memory(hub)
        or chat.archived_at is not None
        or bot.id not in chat.bot_ids
        or not (
            (chat.kind in ("project", "quick") and chat.scope_id == hub)
            or (
                chat.kind == "direct" and chat.scope_id == bot.scope_id and chat.bot_ids == [bot.id]
            )
        )
        or evaluate(bot, ActionRequest(bot.id, None, "read", hub), now).result != "allow"
        or "learning" not in (await workspaces.keys_for_bot(ctx, bot.id) or ())
    ):
        return ()

    project = await scopes.get(ctx, hub)
    if project is None or project.status != "active":
        return ()

    pieces: dict[UUID, ContextPiece] = {}
    for link in await store.known_relations(
        ctx, query, bot_id=bot.id, run_id=run_id, space_id=space_id
    ):
        if (
            link.id in pieces
            or (exact and link.matched.casefold() != query.strip().casefold())
            or link.type not in RELATIONS
            or not _mentioned(link.matched, query)
            or classify(link.src, link.dst) == "sensitive"
            or classify(link.matched) == "sensitive"
        ):
            continue
        # Labels, including imported labels, remain untrusted. Never attach the
        # graph's notes, source quotations, definitions or arbitrary payloads.
        pieces[link.id] = ContextPiece(
            link.id,
            hub,
            "plugin",
            f"{link.src} —{RELATIONS[link.type]}→ {link.dst}",
            f"learning.known:{link.id}",
            "untrusted",
            now,
            tier="tentative",
            text_rank=len(pieces) + 1,
        )
        if len(pieces) == 5:
            break
    return tuple(pieces.values())


def scoped_explanation(
    store: LearningStore,
    workspaces: WorkspaceStore,
    scopes: ScopeStore,
    conversations: ConversationStore,
    clock: Clock,
) -> Callable[[ToolContext, UUID | None, str], Awaitable[str]]:
    """Chat tools cannot expand beyond the same live gate as automatic explanations."""

    async def explain(call: ToolContext, space: UUID | None, concept: str) -> str:
        missing = "当前范围没有可用的已确认联系。"
        ctx, bot = call.tenant, call.bot
        if call.task.conversation_id is None:
            return missing
        chat = await conversations.get(ctx, call.task.conversation_id)
        if chat is None:
            return missing
        settings = await workspaces.settings_for_bot(ctx, bot.id, chat.scope_id)
        boundary = KnowledgeBoundary(
            ctx.user_id,
            bot.scope_id,
            tuple(bot.projects),
            call.task.scope_id,
            read_roots(ctx, bot, settings),
        )
        links = await learning_known(
            store,
            workspaces,
            scopes,
            ctx,
            bot,
            chat,
            boundary,
            concept,
            call.trust,
            clock.now(),
            call.run.id,
            space_id=space,
            exact=True,
        )
        return "\n".join(item.text for item in links) or missing

    return explain
