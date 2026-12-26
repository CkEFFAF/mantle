"""What a review council reads of the learning workspace, and how it goes back (0018 §7)."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.learning.reading import question_text, section_text, visual_text
from mantle.review.service import Subject
from mantle.substrate.duties_protocol import DutyTask
from mantle.substrate.learning_content_protocol import Chapter
from mantle.substrate.learning_protocol import LearningConflict
from mantle.substrate.reviews_protocol import InvalidReview, SubjectKind

from .routes.duties import RETURNS, Duties, Returnable, SendTask

KINDS: dict[SubjectKind, Returnable] = {
    "learning_section": "section",
    "learning_visual": "visual",
    "learning_question": "question",
}
_WRITES: dict[Returnable, str] = {**RETURNS, "section": "learning.write"}
_GOALS = {"interview": "面试", "research": "科研入门", "work": "工作上手", "hobby": "兴趣"}


def learning_scope(ctx: TenantContext) -> str:
    return f"user:{ctx.user_id}/domain:learning/project:hub"


@dataclass(frozen=True, slots=True)
class LearningDesk:
    duties: Duties

    async def _writers(
        self, ctx: TenantContext, kind: Returnable, key: UUID
    ) -> tuple[DutyTask | None, UUID | None]:
        """The task that made it, and the active bot a change goes to."""
        made = await self.duties.tasks.made(ctx, _WRITES[kind], key)
        assigned = (await self.duties.tasks.assignments(ctx)).get(RETURNS[kind])
        chosen = assigned or (made.bot_id if made else None)
        bot = await self.duties.bots.get(ctx, chosen) if chosen else None
        return made, bot.id if bot is not None and bot.status == "active" else None

    async def subject(self, ctx: TenantContext, kind: SubjectKind, key: UUID) -> Subject:
        """The content as it is now. ``LearningConflict``: it was already decided on."""
        what = KINDS.get(kind)
        if what is None:
            raise InvalidReview("kind")
        learning = self.duties.learning
        asked: list[str] = []
        if what == "section":
            section = await learning.library.content.get_section(ctx, key)
            chapter = await learning.library.content.get_chapter(ctx, section.chapter_id)
            if chapter.status != "draft":
                raise LearningConflict(chapter.version)
            book = await learning.library.content.get_book(ctx, chapter.book_id)
            titles = await self._titles(ctx, book.space_id)
            # A read mark or a review changes the version; only new words change the revision.
            version, title = section.revision, section.title
            text = section_text(section, titles)
            asked += [_place(book.title, chapter), f"学习目标：{_GOALS.get(book.goal, book.goal)}"]
            asked += ["本章大纲：" + "；".join(_headings(chapter))]
        elif what == "visual":
            visual = await learning.visuals.store.get_visual(ctx, key)
            if visual.status == "rejected":
                raise LearningConflict(visual.version)
            version, title, text = visual.version, visual.title, visual_text(visual)
            asked.append("一张给学习者看的分步图解，图和说明要对得上")
        else:
            question = await learning.exams.store.get_question(ctx, key)
            if question.status != "draft":
                # Its answer is not for the learner's eyes any more.
                raise LearningConflict(question.version)
            chapter = await self.duties.chapter_of(ctx, question)
            book = await learning.library.content.get_book(ctx, question.book_id)
            version, text = question.version, question_text(question)
            title = str(question.body.get("q") or "题目")
            asked += [_place(book.title, chapter), "一道考核题，附标准答案，还没有采用"]
        made, writer = await self._writers(ctx, what, key)
        if made is not None and (words := _request(made)):
            asked.append("当时的要求：" + words)
        return Subject(
            kind,
            key,
            version,
            learning_scope(ctx),
            title,
            text,
            "\n".join(asked),
            made.bot_id if made else None,
            writer,
        )

    async def _titles(self, ctx: TenantContext, space_id: UUID) -> Mapping[str, str]:
        sources = await self.duties.learning.library.web.sources(ctx, space_id)
        return {str(s.id): s.title for s in sources}

    async def suggested(self, ctx: TenantContext, key: UUID, since: datetime) -> str | None:
        """A section with the bot's suggestions taken as they are, while none is decided on."""
        learning = self.duties.learning
        section = await learning.library.content.get_section(ctx, key)
        blocks, seen = list(section.blocks), set[int]()
        edits = [e for e in await learning.marks.store.edits(ctx, key) if e.created_at]
        for edit in sorted(edits, key=lambda e: e.created_at or since):
            if (
                edit.state == "pending"
                and edit.source != "user"
                and edit.section_revision == section.revision
                and (edit.created_at or since) >= since
                and edit.block_idx not in seen  # Other wordings of the same block come later.
            ):
                seen.add(edit.block_idx)
                blocks[edit.block_idx] = edit.replacement()
        if not seen:
            return None
        chapter = await learning.library.content.get_chapter(ctx, section.chapter_id)
        book = await learning.library.content.get_book(ctx, chapter.book_id)
        shown = replace(section, blocks=tuple(blocks))
        return section_text(shown, await self._titles(ctx, book.space_id))

    async def figure(self, ctx: TenantContext, kind: SubjectKind, key: UUID) -> JsonObject | None:
        """What the player needs to draw a visual."""
        if kind != "learning_visual":
            return None
        visual = await self.duties.learning.visuals.store.get_visual(ctx, key)
        return {
            "id": str(visual.id),
            "title": visual.title,
            "spec": visual.spec,
            "explanation": visual.explanation,
        }

    async def place(self, ctx: TenantContext, kind: SubjectKind, key: UUID) -> JsonObject | None:
        """The chapter a section is read in."""
        if kind != "learning_section":
            return None
        content = self.duties.learning.library.content
        chapter = await content.get_chapter(ctx, (await content.get_section(ctx, key)).chapter_id)
        book = await content.get_book(ctx, chapter.book_id)
        return {"book_id": str(book.id), "space_id": str(book.space_id), "chapter": chapter.idx}

    async def send_back(self, ctx: TenantContext, subject: Subject, letter: str) -> SendTask:
        if subject.writer_bot_id is None:
            raise MantleError(
                ErrorCode.VALIDATION_FAILED,
                "Nobody takes this back",
                status_code=422,
                details={"reason": "还没有负责修改的 Bot。先在生成工坊的分工里选一个，再退回。"},
            )
        what, writer = KINDS[subject.kind], subject.writer_bot_id
        return await self.duties.returned(
            ctx, what, subject.id, subject.version, writer, {"letter": letter}
        )


def _place(book: str, chapter: Chapter) -> str:
    return f"《{book}》第 {chapter.idx + 1} 章「{chapter.title}」"


def _headings(chapter: Chapter) -> list[str]:
    parts = chapter.outline.get("parts")
    rows = parts if isinstance(parts, list) else []
    return [str(row.get("heading", "")) for row in rows if isinstance(row, dict)]


def _request(task: DutyTask) -> str:
    request = task.input.get("request")
    words = request.get("instruction") if isinstance(request, dict) else None
    return words.strip() if isinstance(words, str) else ""
