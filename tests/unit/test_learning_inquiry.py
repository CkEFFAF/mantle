"""Learning questions: ownership, the verified passage and the quick-thread request (0007 §4.2)."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.learning.inquiry import Inquiry, Passage, ResponderUnavailable, question_text
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotChanges, BotDraft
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
    return Inquiry(content, web, visuals, bots)


async def test_verified_source_and_membership() -> None:
    service = await setup_inquiry()
    bot, passage = await service.prepare(ME, BOOK, COACH, ANCHOR, 1)
    assert passage == Passage("索引", "参考书", "索引是一种数据结构。") and bot.id == COACH
    message, brief = question_text(passage, "解释一下")
    assert message == "关于「索引」：解释一下"
    data = json.loads(brief)
    assert data["source_quote"] == "索引是一种数据结构。"
    # Only the selection and its cited sentence, never the rest of the source or section.
    assert "不要发送全文" not in brief and "主键" not in brief
    with pytest.raises(LearningNotFound):
        await service.prepare(ME, UUID(int=90), COACH, ANCHOR, 1)
    with pytest.raises(LearningConflict):
        await service.prepare(ME, BOOK, COACH, ANCHOR, 2)
    with pytest.raises(InvalidLearning):
        await service.prepare(ME, BOOK, COACH, {**ANCHOR, "section_id": "invalid"}, 1)
    with pytest.raises(LearningNotFound):
        await service.prepare(TenantContext(UUID(int=102)), BOOK, COACH, ANCHOR, 1)
    await service.bots.update(ME, COACH, BotChanges(projects=()), 1, NOW)
    with pytest.raises(LearningNotFound):
        await service.prepare(ME, BOOK, COACH, ANCHOR, 1)


async def test_local_agent_coach_may_answer() -> None:
    # 0007 §7.1: a dedicated bot may run on a local agent; the quick thread uses its executor.
    service = await setup_inquiry()
    acp = {"kind": "acp", "device_id": str(UUID(int=50)), "agent": "claude", "cwd": "/w"}
    await service.bots.update(ME, COACH, BotChanges(runtime=acp), 1, NOW)
    bot, _ = await service.prepare(ME, BOOK, COACH, ANCHOR, 1)
    assert bot.runtime["kind"] == "acp"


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
        await service.prepare(ME, BOOK, COACH, anchor, 1)
    await service.visuals.save_visual(ME, replace(candidate, status="approved"), NOW, expected=1)
    _, passage = await service.prepare(ME, BOOK, COACH, anchor, 1)
    assert passage.text == "B+ 树 · 第 2 步\n叶子节点"
    with pytest.raises(InvalidLearning):
        await service.prepare(ME, BOOK, COACH, {**anchor, "step": 2}, 1)
    await service.bots.update(ME, COACH, BotChanges(status="paused"), 1, NOW)
    with pytest.raises(ResponderUnavailable):
        await service.prepare(ME, BOOK, COACH, anchor, 1)
