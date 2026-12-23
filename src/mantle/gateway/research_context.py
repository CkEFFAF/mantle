"""Research project context for native bots: the rules and the current state (m32 §0.4, §4.14).

``research.onboarding`` puts the project's onboarding documents (the manual the owner writes for
bots, e.g. "every conclusion needs 3 seeds") in the stable part of the context, in priority
order. A long document is replaced by its summary with a note that it is a summary.
``research.recent`` adds one short piece after them: ideas with their status, the live queue
and the base codebase card. Only for a live project chat in the research domain that the bot belongs to.
Local agents read the same documents with ``mantle_sdk docs onboarding``.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid5

from mantle.core.tenancy import TenantContext
from mantle.research.records import card_lines
from mantle.runtime.permissions import ActionRequest, evaluate
from mantle.substrate.bots_protocol import Bot
from mantle.substrate.context_protocol import ContextPiece
from mantle.substrate.conversations_protocol import Conversation
from mantle.substrate.research_code_protocol import CodeCardNotFound, CodeCardStore
from mantle.substrate.research_lookup_protocol import ResearchLookup, safe_text
from mantle.substrate.research_protocol import ResearchNotFound, ResearchStore
from mantle.substrate.research_queue_protocol import QueueStore
from mantle.substrate.research_rules_protocol import OnboardingDoc, RuleStore

# A document longer than this goes in as its summary; the bot reads the rest with the SDK.
FULL_TEXT_CHARS = 6000
_RECENT = UUID("8f9c3d5e-2b1a-4c7d-9e0f-1a2b3c4d5e6f")


@dataclass(frozen=True, slots=True)
class ResearchSources:
    rules: RuleStore
    lookup: ResearchLookup
    queue: QueueStore
    archive: ResearchStore
    cards: CodeCardStore


def research_project(bot: Bot, chat: Conversation | None, now: datetime) -> str | None:
    if (
        chat is None
        or chat.kind != "project"
        or chat.archived_at is not None
        or "/domain:research/project:" not in chat.scope_id
        or chat.scope_id not in bot.projects
        or bot.id not in chat.bot_ids
        or bot.status != "active"
        or evaluate(bot, ActionRequest(bot.id, None, "read", chat.scope_id), now).result != "allow"
    ):
        return None
    return chat.scope_id


def onboarding_piece(item: OnboardingDoc, project: str, now: datetime) -> ContextPiece:
    doc = item.doc
    head = f"项目手册 {doc.code}「{safe_text(item.title)[:120]}」第 {doc.revision} 版"
    text = item.text or ""
    if text and len(text) <= FULL_TEXT_CHARS:
        body = text
    elif doc.summary:
        body = f"（摘要；全文用 python -m mantle_sdk docs onboarding 阅读）\n{doc.summary}"
    elif text:
        body = (
            text[:FULL_TEXT_CHARS]
            + "\n…（已截断；全文用 python -m mantle_sdk docs onboarding 阅读）"
        )
    else:
        body = "（没有可读的正文）"
    return ContextPiece(
        doc.id,
        project,
        "plugin",
        f"{head}\n{body}",
        f"research.doc:{doc.id}:{doc.revision}",
        item.trust,
        doc.revised_at or now,
        tier="confirmed",
    )


async def research_pieces(
    sources: ResearchSources,
    ctx: TenantContext,
    bot: Bot,
    chat: Conversation | None,
    now: datetime,
) -> tuple[ContextPiece, ...]:
    """Onboarding documents, then the recent state, for the stable block (priority order)."""
    project = research_project(bot, chat, now)
    if project is None:
        return ()
    onboarding = tuple(
        onboarding_piece(item, project, now)
        for item in await sources.rules.onboarding(ctx, project)
    )
    lines: list[str] = []
    try:
        ideas = await sources.lookup.lookup(ctx, project, "research.ideas")
    except ResearchNotFound:
        ideas = []
    if ideas:
        lines.append("想法与变体：")
        lines += [
            f"- {row.code or row.title} · {row.status}"
            + (f" · {row.summary}" if row.summary else "")
            for row in ideas[:12]
        ]
    items = await sources.queue.items(ctx, project)
    if items:
        lines.append("实验队列：")
        lines += [f"- 队列项 {item.id} · {item.state}" for item in items[:10]]
    for repo in (await sources.archive.repos(ctx, project))[:2]:
        try:
            card = await sources.cards.get(ctx, repo.id)
        except CodeCardNotFound:
            continue
        lines += card_lines(repo.name, card)
    if not lines:
        return onboarding
    return (
        *onboarding,
        ContextPiece(
            uuid5(_RECENT, f"{ctx.user_id}:{project}"),
            project,
            "plugin",
            "项目现状（research.recent）\n" + "\n".join(lines),
            "research.recent",
            "untrusted",
            now,
            tier="tentative",
        ),
    )
