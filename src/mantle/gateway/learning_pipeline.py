"""Carry a book on by itself: after one section the next and its diagrams, then checks and a question.

The owner approves outlines and starts, pauses or continues; nothing here publishes anything.
"""

import logging
from collections.abc import Collection, Mapping
from contextlib import suppress
from dataclasses import dataclass
from uuid import UUID, uuid5

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.learning.workshop import (
    CHECK,
    OPEN,
    VISUAL,
    WRITE,
    Next,
    Progress,
    anew,
    figure_of,
    for_chapter,
    issues_of,
    next_of,
    note_of,
    progress_of,
)
from mantle.substrate.duties_protocol import PLAN, DutyConflict, DutyNotFound, DutyTask
from mantle.substrate.learning_content_protocol import Book, Chapter, Section
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict, LearningNotFound
from mantle.substrate.learning_visuals_protocol import Visual

from .routes.duties import Duties, Feedback

_log = logging.getLogger(__name__)
_TRY = UUID("6f6f0f0e-6f0b-4a57-9d6e-6b2f1c6c7a31")
_SKIP = (DutyNotFound, DutyConflict, LearningNotFound, LearningConflict, InvalidLearning)


@dataclass(frozen=True, slots=True)
class Workshop:
    book: Book
    chapters: list[Chapter]
    sections: Mapping[UUID, list[Section]]
    tasks: list[DutyTask]
    visuals: list[Visual]
    """Of this book, not looked at yet."""
    progress: Progress
    steps: list[Next]
    """What could start now, whether or not a bot has that duty."""
    assigned: Mapping[str, UUID]

    @property
    def can_continue(self) -> bool:
        return any(step.duty in self.assigned for step in self.steps)


class Pipeline:
    def __init__(self, duties: Duties) -> None:
        self.duties = duties
        self.content = duties.learning.library.content

    async def look(self, ctx: TenantContext, book_id: UUID) -> Workshop:
        book = await self.content.get_book(ctx, book_id)
        chapters = sorted(await self.content.chapters(ctx, book_id), key=lambda c: c.idx)
        sections = {c.id: await self._sections(ctx, c.id) for c in chapters}
        targets = [book.space_id, *sections, *(s.id for rows in sections.values() for s in rows)]
        tasks = await self.duties.tasks.about(ctx, targets, limit=500)
        nodes = {node for c in chapters for node in c.node_ids}
        drawn = {
            str((t.output or {}).get("draft_id"))
            for t in tasks
            if t.duty == VISUAL and for_chapter(t) in {str(c.id) for c in chapters}
        }
        visuals = [
            v
            for v in await self.duties.learning.visuals.store.visuals(
                ctx, book.space_id, status="candidate"
            )
            if str(v.id) in drawn or nodes.intersection(v.node_ids)
        ]
        sources = await self.duties.learning.library.web.sources(ctx, book.space_id)
        return Workshop(
            book,
            chapters,
            sections,
            tasks,
            visuals,
            progress_of(chapters, sections, tasks, len(visuals), len(sources)),
            []
            if book.status == "archived"
            else [
                step for c in chapters for step in next_of(c, sections[c.id], tasks, book.space_id)
            ],
            await self.duties.tasks.assignments(ctx),
        )

    async def _sections(self, ctx: TenantContext, chapter_id: UUID) -> list[Section]:
        return sorted(await self.content.sections(ctx, chapter_id), key=lambda s: s.idx)

    async def _start(
        self,
        ctx: TenantContext,
        steps: list[Next],
        tasks: list[DutyTask],
        assigned: Mapping[str, UUID],
    ) -> int:
        started = 0
        for step in steps:
            if step.duty not in assigned:
                continue
            data: JsonObject = {}
            if step.chapter_id is not None:
                data = {"chapter_id": str(step.chapter_id)}
            if step.section_id is not None:
                data |= {"section_id": str(step.section_id), "figure": step.figure}
            mark = step.figure or str(step.chapter_id or step.target)
            tries = sum(
                t.duty == step.duty
                and mark in (figure_of(t) or for_chapter(t), t.subject.get("section_id"))
                for t in tasks
            )
            try:
                bot = await self.duties.bot(ctx, step.duty, None)
                # Two calls at once see the same number of tries, so the second one conflicts
                # instead of paying for the same section twice.
                key = uuid5(_TRY, f"{ctx.user_id}:{step.duty}:{mark}:{tries}")
                await self.duties.submit(ctx, step.duty, step.target, bot, data, key=key)
                started += 1
            except _SKIP:
                _log.info("Learning step skipped", extra={"duty": step.duty})
        return started

    async def carry_on(self, ctx: TenantContext, book_id: UUID) -> int:
        """Start everything that can start in this book. Returns how many tasks were made."""
        now = await self.look(ctx, book_id)
        return await self._start(ctx, now.steps, now.tasks, now.assigned)

    async def advance(self, ctx: TenantContext, task: DutyTask) -> None:
        """After a section was written, what comes next in its chapter."""
        chapter_id = for_chapter(task)
        if task.duty != WRITE or task.status != "done" or chapter_id is None:
            return
        try:
            chapter = await self.content.get_chapter(ctx, UUID(chapter_id))
            book = await self.content.get_book(ctx, chapter.book_id)
            if book.status == "archived":
                return
            sections = await self._sections(ctx, chapter.id)
        except LearningNotFound:
            return  # Removed meanwhile.
        tasks = await self.duties.tasks.about(ctx, [chapter.id, *(s.id for s in sections)])
        steps = next_of(chapter, sections, tasks, book.space_id)
        await self._start(ctx, steps, tasks, await self.duties.tasks.assignments(ctx))

    async def pause(self, ctx: TenantContext, book_id: UUID) -> int:
        """Stop what is queued or running for this book. What is written stays."""
        now = await self.look(ctx, book_id)
        going = [
            e.task.id
            for e in now.progress.log
            if e.task.status in OPEN and e.task.duty != PLAN and e.chapter is not None
        ]
        return await self.duties.tasks.cancel(ctx, going, self.duties.clock.now())

    async def rewrite(self, ctx: TenantContext, book_id: UUID, sections: Collection[UUID]) -> int:
        """Have these sections written anew. The text they have now stays as a revision."""
        now = await self.look(ctx, book_id)
        where = {s.id: c for c in now.chapters for s in now.sections[c.id]}
        if not where.keys() >= set(sections):
            raise LearningNotFound
        if any(where[key].status == "final" for key in sections):
            raise LearningConflict(now.book.version)
        bot = await self.duties.bot(ctx, WRITE, None)
        started = 0
        for key in dict.fromkeys(sections):
            before = [t for t in now.tasks if t.duty == WRITE and anew(t) == str(key)]
            if any(t.status in OPEN for t in before):
                continue
            mark = uuid5(_TRY, f"{ctx.user_id}:anew:{key}:{len(before)}")
            data: JsonObject = {"section_id": str(key)}
            with suppress(DutyConflict):  # Asked for twice at once.
                await self.duties.submit(ctx, WRITE, where[key].id, bot, data, key=mark)
                started += 1
        return started

    async def settle(
        self, ctx: TenantContext, book_id: UUID, task_id: UUID, accept: bool
    ) -> DutyTask | None:
        """Take or leave what a check found. Taken, the writer suggests the changes."""
        now = await self.look(ctx, book_id)
        entry = next((e for e in now.progress.log if e.task.id == task_id), None)
        if entry is None or entry.task.duty != CHECK or entry.section is None:
            raise DutyNotFound
        task, section, issues = entry.task, entry.section, issues_of(entry.task)
        if task.status != "done" or task.feedback is not None or not issues:
            raise DutyConflict
        send = None
        if accept:
            writer = now.assigned.get("learning.rewrite") or now.assigned.get(WRITE)
            words: JsonObject = {
                "instruction": "按审校意见逐条修改",
                "letter": note_of(issues),
                "source_ids": [],
            }
            send = await self.duties.returned(
                ctx, "section", section.id, section.revision, writer, words
            )
        verdict = Feedback(decision="adopt" if accept else "reject").model_dump(mode="json")
        async with self.duties.db.unit_of_work(ctx) as work:
            made = await send(work) if send else None
            await self.duties.tasks.feedback(
                ctx, task_id, verdict, self.duties.clock.now(), work=work
            )
        return made
