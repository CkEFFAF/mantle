"""L-06: a bounded, read-only question about a passage or a figure in a book."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_protocol import Bot, BotStore
from mantle.substrate.learning_content_protocol import ContentStore
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    LearningStore,
)
from mantle.substrate.learning_visuals_protocol import VisualStore
from mantle.substrate.workspaces_protocol import WorkspaceStore, bot_workspace_domains

from .marks import _check_anchor

type Answer = Callable[[TenantContext, Bot, str], Awaitable[str]]
RESPONDERS = frozenset({"study-coach", "reviewer", "research-partner"})


class ResponderUnavailable(Exception):
    """An ACP or paused bot may not silently fall back to a hosted model."""


@dataclass(frozen=True)
class Passage:
    text: str
    source_title: str = ""
    source_quote: str = ""


def _id(raw: object) -> UUID:
    if not isinstance(raw, str):
        raise InvalidLearning("anchor")
    try:
        return UUID(raw)
    except ValueError:
        raise InvalidLearning("anchor") from None


@dataclass
class Inquiry:
    content: ContentStore
    web: LearningStore
    visuals: VisualStore
    bots: BotStore
    answer: Answer
    workspaces: WorkspaceStore | None = None

    async def _bot(self, ctx: TenantContext, bot_id: UUID) -> Bot:
        bot = await self.bots.get(ctx, bot_id)
        if (
            bot is None
            or bot.slug not in RESPONDERS
            or "learning" not in await bot_workspace_domains(self.workspaces, ctx, bot)
        ):
            raise LearningNotFound
        if bot.status != "active" or bot.runtime.get("kind") != "native":
            raise ResponderUnavailable
        return bot

    async def _passage(
        self, ctx: TenantContext, book_id: UUID, anchor: JsonObject, revision: int
    ) -> Passage:
        section = await self.content.get_section(ctx, _id(anchor.get("section_id")))
        chapter = await self.content.get_chapter(ctx, section.chapter_id)
        if chapter.book_id != book_id:
            raise LearningNotFound
        book = await self.content.get_book(ctx, book_id)
        if book.status == "archived" or chapter.status not in ("draft", "final"):
            raise LearningNotFound
        if section.revision != revision:
            raise LearningConflict(section.revision)
        _check_anchor(section, anchor, "comment")
        block = section.blocks[int(str(anchor["block_idx"]))]
        if anchor.get("kind") == "visual":
            figure = await self.visuals.get_visual(ctx, _id(anchor.get("figure_id")))
            if (
                figure.space_id != book.space_id
                or figure.status != "approved"
                or block["visual_id"] not in (str(figure.id), figure.key)
            ):
                raise LearningNotFound
            steps, step = figure.spec.get("steps"), int(str(anchor["step"]))
            if not isinstance(steps, list) or step >= len(steps):
                raise InvalidLearning("step")
            info = steps[step]
            if not isinstance(info, dict):
                raise InvalidLearning("step")
            caption = str(info.get("say") or info.get("caption") or "")
            return Passage(f"{figure.title} · 第 {step + 1} 步\n{caption}")
        if block["t"] != "p":
            raise InvalidLearning("anchor")
        sentences = block.get("s")
        assert isinstance(sentences, list)
        sentence = next(
            s for s in sentences if isinstance(s, dict) and s.get("sid") == anchor["sid"]
        )
        assert isinstance(sentence, dict)
        quote = str(anchor["quote"])
        cite = sentence.get("cite")
        if not isinstance(cite, dict) or cite.get("kind") != "source":
            return Passage(quote)
        source = await self.web.get_source(ctx, _id(cite.get("source_id")))
        if source.space_id != book.space_id or source.status == "removed":
            raise LearningNotFound
        evidence = cite.get("quote")
        if not isinstance(evidence, str) or not evidence.strip() or evidence not in source.text:
            return Passage(quote)
        return Passage(quote, source.title, evidence)

    async def ask(
        self,
        ctx: TenantContext,
        book_id: UUID,
        bot_id: UUID,
        anchor: JsonObject,
        revision: int,
        question: str,
        history: list[tuple[str, str]],
    ) -> tuple[Passage, str]:
        bot = await self._bot(ctx, bot_id)
        passage = await self._passage(ctx, book_id, anchor, revision)
        data = json.dumps(
            {
                "selection": passage.text,
                "source_quote": passage.source_quote,
                "previous_questions_and_answers": history,
                "question": question,
            },
            ensure_ascii=False,
        )
        answer = await self.answer(ctx, bot, data)
        # A slow provider may have outlived the user's access or the displayed text.
        if (await self._bot(ctx, bot_id)).version != bot.version or (
            await self._passage(ctx, book_id, anchor, revision)
        ) != passage:
            raise LearningConflict(revision)
        return passage, answer
