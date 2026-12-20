"""Read-only learning Q&A: ownership, minimum context, late responses."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.learning.inquiry import Inquiry, Passage, ResponderUnavailable
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import Bot, BotChanges, BotDraft
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.learning_content_fakes import InMemoryContentStore
from mantle.substrate.learning_content_protocol import Book, Chapter, Section
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    Source,
    Space,
)
from mantle.substrate.learning_visuals_fakes import InMemoryVisualStore
from mantle.substrate.learning_visuals_protocol import Visual

NOW = datetime(2026, 12, 21, tzinfo=UTC)
ME = TenantContext(UUID(int=101))
SPACE, BOOK, CHAPTER, SEC, COACH, SOURCE, FIG = [UUID(int=i) for i in range(1, 8)]
ANCHOR: JsonObject = {
    "chapter_id": str(CHAPTER),
    "section_id": str(SEC),
    "block_idx": 0,
    "sid": "s_aa",
    "quote": "索引",
    "offset": 0,
}


async def setup_inquiry() -> Inquiry:
    web = InMemoryLearningStore()
    await web.save_space(ME, Space(SPACE, "SQL"), NOW)
    await web.add_source(
        ME,
        Source(SOURCE, "参考书", "text", "不要发送全文。索引是一种数据结构。", "a" * 64, SPACE),
        NOW,
    )
    content = InMemoryContentStore({(ME.user_id, SPACE)})
    await content.save_book(ME, Book(BOOK, SPACE, "数据库"), NOW)
    await content.save_chapter(ME, Chapter(CHAPTER, BOOK, 0, "结构", status="draft"), NOW)
    await content.save_section(
        ME,
        Section(
            SEC,
            CHAPTER,
            0,
            "树",
            (
                {
                    "t": "p",
                    "s": [
                        {
                            "sid": "s_aa",
                            "text": "索引和主键",
                            "cite": {
                                "kind": "source",
                                "source_id": str(SOURCE),
                                "quote": "索引是一种数据结构。",
                            },
                        }
                    ],
                },
                {"t": "fig", "visual_id": "tree"},
            ),
        ),
        NOW,
    )
    bots = InMemoryBotStore(InMemoryEventLog(FakeClock(NOW)))
    await bots.create(
        ME,
        BotDraft(
            COACH,
            "study-coach",
            "教练",
            "#000000",
            sample_template(),
            projects=(f"user:{ME.user_id}/domain:learning/project:hub",),
        ),
        NOW,
    )
    visuals = InMemoryVisualStore({(ME.user_id, SPACE)})

    async def complete(ctx: TenantContext, bot: Bot, payload: str) -> str:
        assert bot.id == COACH and ctx == ME
        assert "不要发送全文" not in payload and "主键" not in payload
        return str(json.loads(payload)["selection"])

    return Inquiry(content, web, visuals, bots, complete)


async def test_verified_source_and_revocation_during_generation() -> None:
    service = await setup_inquiry()
    passage, answer = await service.ask(ME, BOOK, COACH, ANCHOR, 1, "解释一下", [])
    assert passage == Passage("索引", "参考书", "索引是一种数据结构。") and answer == "索引"
    with pytest.raises(LearningNotFound):
        await service.ask(ME, UUID(int=90), COACH, ANCHOR, 1, "解释", [])
    with pytest.raises(LearningConflict):
        await service.ask(ME, BOOK, COACH, ANCHOR, 2, "解释", [])
    with pytest.raises(InvalidLearning):
        await service.ask(ME, BOOK, COACH, {**ANCHOR, "section_id": "invalid"}, 1, "解释", [])

    async def revoke(ctx: TenantContext, bot: Bot, payload: str) -> str:
        await service.bots.update(ctx, bot.id, BotChanges(projects=()), bot.version, NOW)
        return "late reply"

    with pytest.raises(LearningNotFound):
        await replace(service, answer=revoke).ask(ME, BOOK, COACH, ANCHOR, 1, "解释", [])


async def test_only_the_selected_approved_figure_and_active_coach() -> None:
    service = await setup_inquiry()
    anchor: JsonObject = {
        **ANCHOR,
        "block_idx": 1,
        "kind": "visual",
        "figure_id": str(FIG),
        "visual_id": "tree",
        "step": 1,
        "elements": [],
    }
    candidate = await service.visuals.save_visual(
        ME,
        Visual(
            FIG,
            SPACE,
            "tree",
            "B+ 树",
            "lab",
            {"steps": [{"say": "根节点"}, {"say": "叶子节点"}]},
            {},
        ),
        NOW,
    )
    with pytest.raises(LearningNotFound):
        await service.ask(ME, BOOK, COACH, anchor, 1, "解释", [])
    await service.visuals.save_visual(ME, replace(candidate, status="approved"), NOW, expected=1)
    _, answer = await service.ask(ME, BOOK, COACH, anchor, 1, "解释", [])
    assert answer == "B+ 树 · 第 2 步\n叶子节点"
    with pytest.raises(InvalidLearning):
        await service.ask(ME, BOOK, COACH, {**anchor, "step": 2}, 1, "解释", [])
    await service.bots.update(ME, COACH, BotChanges(status="paused"), 1, NOW)
    with pytest.raises(ResponderUnavailable):
        await service.ask(ME, BOOK, COACH, anchor, 1, "解释", [])
