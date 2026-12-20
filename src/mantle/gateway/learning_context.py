"""Optional learning.known context for the owner's learning coach (m31 §4.13)."""

import re
from datetime import datetime
from uuid import UUID

from mantle.context.protocol import KnowledgeBoundary
from mantle.context.sensitivity import classify
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel
from mantle.learning.known import RELATIONS
from mantle.runtime.permissions import ActionRequest, evaluate
from mantle.substrate.bots_protocol import Bot, bot_scope
from mantle.substrate.context_protocol import ContextPiece
from mantle.substrate.conversations_protocol import Conversation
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
            (chat.kind == "project" and chat.scope_id == hub)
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
    for link in await store.known_relations(ctx, query):
        if (
            link.id in pieces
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
