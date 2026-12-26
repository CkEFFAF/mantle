"""Prepare tenant-bound learning snapshots and persist checked candidates only."""

from contextlib import suppress
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime
from typing import cast
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.learning.content import Library
from mantle.learning.duties import DUTIES, PLAN, validate_input, validate_output
from mantle.learning.exams import Exams
from mantle.learning.marks import Marks
from mantle.learning.plans import (
    EXCERPT,
    PlanSource,
    check_plan,
    paper_passages,
    with_paper_text,
)
from mantle.learning.practice import Practice
from mantle.learning.sources import BRIEF_TEXT
from mantle.learning.visuals import Visuals
from mantle.learning.workshop import place_of, section_of
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_protocol import BotStore
from mantle.substrate.database import Database
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.duties_protocol import DutyNotFound, DutyStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_content import PostgresContentStore
from mantle.substrate.learning_exam import PostgresExamStore
from mantle.substrate.learning_marks import PostgresMarkStore
from mantle.substrate.learning_practice import PostgresPracticeStore
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    Space,
)
from mantle.substrate.learning_visuals import PostgresVisualStore
from mantle.substrate.learning_visuals_protocol import VisualKind
from mantle.substrate.papers import PostgresPaperStore
from mantle.substrate.papers_protocol import PaperStore
from mantle.substrate.workspaces import PostgresWorkspaceStore
from mantle.substrate.workspaces_protocol import WorkspaceStore, bot_workspace_domains


def _cited(blocks: list[JsonObject]) -> set[str]:
    """The materials these blocks quote."""
    found: set[str] = set()
    for block in blocks:
        for sentence in cast(list[JsonObject], block.get("s", [])):
            cite = sentence.get("cite")
            if isinstance(cite, dict) and "source_id" in cite:
                found.add(str(cite["source_id"]))
    return found


def _asked(data: JsonObject) -> JsonObject:
    """The input without the text around the work: it may change while the bot writes or draws."""
    out = dict(data)
    for name, around in (("section", ("before",)), ("place", ("section", "text"))):
        part = data.get(name)
        if isinstance(part, dict):
            out[name] = {k: v for k, v in part.items() if k not in around}
    return out


def _rings(chain: tuple[JsonObject, ...]) -> list[JsonValue]:
    return [
        {"idx": i, "text": str(ring.get("text", ""))[:300], "keys": ring.get("keys") or []}
        for i, ring in enumerate(chain)
    ]


@dataclass
class LearningDrafts:
    library: Library
    exams: Exams
    marks: Marks
    visuals: Visuals
    bots: BotStore | None = None
    assignments: DutyStore | None = None
    workspaces: WorkspaceStore | None = None
    papers: PaperStore | None = None

    async def _rewrite_bot(self, ctx: TenantContext, bot_id: UUID) -> int:
        if not self.bots or not self.assignments:
            raise LearningNotFound
        bot = await self.bots.get(ctx, bot_id)
        if not bot or "learning" not in await bot_workspace_domains(self.workspaces, ctx, bot):
            raise LearningNotFound
        assigned = (await self.assignments.assignments(ctx)).get("learning.rewrite")
        if bot.status != "active" or assigned != bot.id:
            raise LearningConflict(bot.version)
        return bot.version

    async def _previous(
        self,
        ctx: TenantContext,
        duty: str,
        snapshot: JsonObject,
        previous: str,
        returning: bool,
    ) -> JsonObject:
        """The version the owner sent back, only from the place this duty may write to."""
        if duty == "learning.visual":
            visual = await self.visuals.store.get_visual(ctx, UUID(previous))
            if str(visual.space_id) != snapshot["space_id"]:
                raise LearningNotFound
            if visual.status == "candidate" and not returning:
                raise LearningConflict(visual.version)
            return {
                "key": visual.key,
                "title": visual.title,
                "kind": visual.kind,
                "spec": deepcopy(visual.spec),
                "explanation": deepcopy(visual.explanation),
                "node_ids": [str(n) for n in visual.node_ids],
            }
        question = await self.exams.store.get_question(ctx, UUID(previous))
        if (
            str(question.book_id) != snapshot["book_id"]
            or question.chapter_idx != snapshot["chapter_idx"]
        ):
            raise LearningNotFound
        return {
            "type": question.type,
            "body": deepcopy(question.body),
            "answer": deepcopy(question.answer),
            "hints": list[JsonValue](question.hints),
            "explain": question.explain,
        }

    async def _plan(
        self,
        ctx: TenantContext,
        space_id: UUID,
        snapshot: JsonObject,
        previous: str | None,
        new_space: Space | None,
    ) -> JsonObject:
        """The learner's own points and this space's materials. Nothing from a research project is
        included, imported copies neither: this session can reach the web (0020 §3)."""
        web = self.library.web
        space = new_space or next((s for s in await web.spaces(ctx) if s.id == space_id), None)
        if new_space is not None:
            snapshot["created_space_id"] = str(new_space.id)
        if space is None:
            raise LearningNotFound
        members = {m.node_id for m in await web.memberships(ctx, space_id)}
        everything = await web.nodes(ctx)
        inside = sorted((n for n in everything if n.id in members), key=lambda n: n.id)[:120]
        known = [n.label for n in everything if n.known_state == "confirmed"][:200]
        sources: list[JsonValue] = []
        present = await web.sources(ctx, space_id)
        private = any(s.kind == "research" for s in present)
        for meta in [s for s in present if s.kind != "research"][:6]:
            full = await web.get_source(ctx, meta.id)
            sources.append({"id": str(full.id), "title": full.title, "text": full.text[:EXCERPT]})
        snapshot.update(
            space_title=space.title,
            nodes=[
                {
                    "id": str(n.id),
                    "label": n.label,
                    # It may be drawn from the imported research.
                    "gist": "" if private else n.gist,
                    "known_state": n.known_state,
                }
                for n in inside
            ],
            known=list[JsonValue](known),
            links=[],
            sources=sources,
        )
        if previous is not None:
            if self.assignments is None:
                raise LearningNotFound
            try:
                task = await self.assignments.get(ctx, UUID(previous))
            except DutyNotFound:
                raise LearningNotFound from None
            if task.duty != PLAN or task.subject != {"space_id": str(space_id)}:
                raise LearningNotFound
            if task.output is None:
                raise LearningConflict(1)
            snapshot["previous"] = deepcopy(task.output)
        return snapshot

    async def resolve_plan(
        self, ctx: TenantContext, data: JsonObject, output: JsonObject
    ) -> JsonObject:
        """Check a plan against what the bot was given, and fill in the passages of papers."""
        validate_output(PLAN, {"space_id": data["space_id"]}, data, output)
        request = data.get("request")
        web = isinstance(request, dict) and request.get("web") is True
        own = {str(s["id"]): str(s["text"]) for s in cast(list[JsonObject], data["sources"])}
        plan = await with_paper_text(self.papers, ctx, check_plan(output, web=web, own=own))
        return cast(JsonObject, plan.model_dump(mode="json"))

    async def resolve_section(
        self, ctx: TenantContext, data: JsonObject, output: JsonObject
    ) -> JsonObject:
        """Check a section, with the passages of papers it found read by the server."""
        subject: JsonObject = {"chapter_id": data["chapter_id"]}
        validate_output("learning.write", subject, data, output)
        found = [
            PlanSource.model_validate(s) for s in cast(list[JsonValue], output.get("found", []))
        ]
        if not found:
            return output
        read = await paper_passages(self.papers, ctx, found)
        full: JsonObject = {**output, "found": [s.model_dump(mode="json") for s in read]}
        validate_output("learning.write", subject, data, full)
        return full

    async def _keep_found(
        self, ctx: TenantContext, space_id: UUID, output: JsonObject
    ) -> list[JsonObject]:
        """Save the sources the section really cites and point its sentences at them. Every diagram
        it asks for gets the key it will be drawn under."""
        blocks = cast(list[JsonObject], deepcopy(output["blocks"]))
        for block in blocks:
            if block.get("t") == "fig" and "visual_id" not in block:
                block["visual_id"] = f"fig-{self.library.new_id().hex[-16:]}"
        cites = [
            cite
            for block in blocks
            for sentence in cast(list[JsonObject], block.get("s", []))
            if isinstance(cite := sentence.get("cite"), dict) and cite.get("kind") == "source"
        ]
        for raw in cast(list[JsonValue], output.get("found", [])):
            source = PlanSource.model_validate(raw)
            using = [cite for cite in cites if cite["source_id"] == source.key]
            if not using:
                continue
            kept = await self.library.keep_source(
                ctx,
                space_id,
                source.title,
                source.excerpt,
                url=source.url,
                paper_id=source.paper_id,
            )
            for cite in using:
                cite["source_id"] = str(kept)
        return blocks

    async def prepare(
        self,
        ctx: TenantContext,
        duty: str,
        subject: JsonObject,
        data: JsonObject,
        *,
        asked_at: datetime | None = None,
        returning: bool = False,
        new_space: Space | None = None,
    ) -> JsonObject:
        """Only the requested material, one chapter or one section, never a chat history.

        ``asked_at`` is when a finished task was made: materials added since are left out, so what
        another chapter's writer found does not undo this one. ``returning``: the caller sends the
        previous version back in the same transaction that makes the task.
        """
        request = validate_input(duty, subject, data)
        spec = DUTIES[duty]
        snapshot: JsonObject = {**subject, "version": spec.version, "request": deepcopy(data)}
        key = UUID(str(subject[spec.subject_key]))
        web = self.library.web
        content = self.library.content
        practice = self.exams.practice.store
        if duty == PLAN:
            return await self._plan(ctx, key, snapshot, request.previous_id, new_space)
        if duty == "learning.feynman.check":
            feynman = await practice.get_feynman(ctx, key)
            if not feynman.attempts:
                raise LearningConflict(feynman.version)
            snapshot.update(
                question=feynman.question,
                chain=_rings(feynman.chain),
                rings=len(feynman.chain),
                attempt=len(feynman.attempts) - 1,
                text=str(feynman.attempts[-1].get("text", "")),
            )
            return snapshot
        if duty == "learning.interview":
            interview = await practice.get_interview(ctx, key)
            turns = interview.turns
            if interview.finished_at is not None or not turns or "a" not in turns[-1]:
                raise LearningConflict(interview.version)
            snapshot.update(
                question=interview.question,
                chain=_rings(interview.chain),
                rings=len(interview.chain),
                covered=list[JsonValue](interview.covered),
                turns=list[JsonValue](deepcopy(turns)),
                turn=len(turns) - 1,
                text=str(turns[-1]["a"]),
            )
            return snapshot
        if duty == "learning.grade":
            review = await self.exams.review_input(ctx, key)
            snapshot.update(review)
            return snapshot
        if duty == "learning.extract":
            source = await web.get_source(ctx, key)
            snapshot["sources"] = [
                {"id": str(source.id), "title": source.title, "text": source.text[:BRIEF_TEXT]}
            ]
            if source.space_id is not None:
                snapshot["space_id"] = str(source.space_id)
            return snapshot

        chapter_nodes: tuple[UUID, ...] | None = None
        written: list[JsonObject] = []
        if spec.subject_key == "space_id":
            space_id = key
        else:
            if spec.subject_key == "section_id":
                section = await content.get_section(ctx, key)
                if request.block_idx is not None and request.bot_id is not None:
                    # A selection grants exactly one block. No surrounding text,
                    # private feedback, annotations, unselected sources or graph.
                    chapter = await content.get_chapter(ctx, section.chapter_id)
                    book = await content.get_book(ctx, chapter.book_id)
                    if book.status == "archived":
                        raise LearningNotFound
                    if chapter.status != "draft" or section.revision != request.expected_revision:
                        raise LearningConflict(section.revision)
                    idx = request.block_idx
                    if idx >= len(section.blocks) or section.blocks[idx]["t"] not in (
                        "p",
                        "list",
                        "note",
                        "sum",
                        "ans30",
                    ):
                        raise InvalidLearning("block_idx")
                    snapshot.update(
                        bot_version=await self._rewrite_bot(ctx, UUID(request.bot_id)),
                        space_id=str(book.space_id),
                        chapter_version=chapter.version,
                        chapter_id=str(chapter.id),
                        section_revision=section.revision,
                        section_version=section.version,
                        block=deepcopy(section.blocks[idx]),
                    )
                    return snapshot
                snapshot.update(
                    section_version=section.version,
                    section_title=section.title,
                    blocks=list[JsonValue](deepcopy(section.blocks)),
                    feedback=section.feedback,
                )
                written = list(section.blocks)
                key = section.chapter_id
            chapter = await content.get_chapter(ctx, key)
            book = await content.get_book(ctx, chapter.book_id)
            space_id = book.space_id
            chapter_nodes = chapter.node_ids
            if (
                (duty == "learning.outline" and chapter.status != "outline")
                or (duty == "learning.write" and chapter.status in ("outline", "final"))
                or (duty == "learning.rewrite" and chapter.status == "final")
            ):
                raise LearningConflict(chapter.version)
            snapshot.update(
                chapter_id=str(chapter.id),
                chapter_version=chapter.version,
                chapter_title=chapter.title,
                chapter_idx=chapter.idx,
                outline=deepcopy(chapter.outline),
                book_id=str(book.id),
                book_title=book.title,
                depth=book.depth,
                goal=book.goal,
            )
            if duty == "learning.write":
                before = await content.sections(ctx, key)
                if request.section_id is not None:
                    old = next((s for s in before if str(s.id) == request.section_id), None)
                    if old is None:
                        raise LearningNotFound
                    available: int | None = old.idx
                    written = list(old.blocks)
                    snapshot["section_revision"] = old.revision
                    snapshot["previous"] = {
                        "title": old.title,
                        "blocks": list[JsonValue](deepcopy(old.blocks)),
                    }
                else:
                    occupied = {s.idx for s in before}
                    written = [block for s in before for block in s.blocks]
                    available = next((idx for idx in range(20) if idx not in occupied), None)
                if available is None:
                    raise LearningConflict(chapter.version)
                snapshot["idx"] = available
                snapshot["section"] = section_of(chapter, before, available)

        if request.chapter_id is not None:
            chapter = await content.get_chapter(ctx, UUID(request.chapter_id))
            if (await content.get_book(ctx, chapter.book_id)).space_id != space_id:
                raise LearningNotFound
            chapter_nodes = chapter.node_ids
            snapshot["chapter"] = {
                "title": chapter.title,
                "outline": deepcopy(chapter.outline),
            }
            if request.section_id is not None and request.figure is not None:
                section = await content.get_section(ctx, UUID(request.section_id))
                place = place_of(section, request.figure)
                if section.chapter_id != chapter.id or place is None:
                    raise LearningNotFound  # The text was written anew without it.
                snapshot["place"] = place
        if not any(space.id == space_id for space in await web.spaces(ctx)):
            raise LearningNotFound
        snapshot["space_id"] = str(space_id)
        if request.previous_id is not None:
            snapshot["previous"] = await self._previous(
                ctx, duty, snapshot, request.previous_id, returning
            )
        members = {m.node_id for m in await web.memberships(ctx, space_id)}
        if chapter_nodes is not None:
            members.intersection_update(chapter_nodes)
        node_ids = tuple(sorted(members)[:120])
        nodes = await web.nodes(ctx, ids=node_ids) if node_ids else []
        snapshot["nodes"] = [
            {"id": str(n.id), "label": n.label, "gist": n.gist, "known_state": n.known_state}
            for n in sorted(nodes, key=lambda n: n.id)
        ]
        links = await web.links(ctx, node_ids=node_ids) if node_ids else []
        internal = [link for link in links if link.src in node_ids and link.dst in node_ids]
        snapshot["links"] = [
            {
                "id": str(link.id),
                "src": str(link.src),
                "dst": str(link.dst),
                "type": link.type,
                "verified": link.verified,
                "text": link.note or link.reason,
            }
            for link in sorted(internal, key=lambda link: link.id)[:60]
        ]
        selected = [UUID(s) for s in request.source_ids]
        if "source_ids" not in data and (
            duty in ("learning.write", "learning.check") or request.letter
        ):
            stored = [
                s
                for s in await web.sources(ctx, space_id)
                if asked_at is None or s.created_at is None or s.created_at <= asked_at
            ]
            present = [s.id for s in stored]
            outline = snapshot.get("outline")
            chosen = outline.get("sources") if isinstance(outline, dict) else None
            wanted = {str(s) for s in chosen} if isinstance(chosen, list) else set()
            # The plan names what each chapter rests on (0020). Removed ones are left out. What the
            # text already cites comes first: the writer may have found it later.
            pool = [s for s in present if str(s) in wanted] or present
            cited = _cited(written)
            first = [s for s in present if str(s) in cited]
            selected = [*first, *(s for s in pool if s not in first)][:6]
            if duty == "learning.write":
                # Copies of a research project, and links drawn from one, never enter a session
                # that reaches the web (§3).
                private = {s.id for s in await web.sources(ctx) if s.kind == "research"}
                if private.isdisjoint(present) and private.isdisjoint(
                    e.source_id for link in internal for e in link.evidence
                ):
                    snapshot["web"] = True
        materials: list[JsonValue] = []
        for source_id in selected:
            material = await web.get_source(ctx, source_id)
            if material.space_id != space_id:
                raise LearningNotFound
            materials.append(
                {"id": str(material.id), "title": material.title, "text": material.text[:2500]}
            )
        snapshot["sources"] = materials
        return snapshot

    async def write(
        self,
        ctx: TenantContext,
        duty: str,
        subject: JsonObject,
        data: JsonObject,
        output: JsonObject,
        author: str,
        *,
        asked_at: datetime | None = None,
    ) -> JsonObject:
        """Refetch the authorized input before writeback. Never trust model-supplied routing."""
        request = data.get("request")
        if not isinstance(request, dict):
            raise InvalidLearning("snapshot")
        if duty == PLAN:
            # Only a proposal: the points and materials may have changed while the bot read.
            return await self.resolve_plan(ctx, data, output)
        current = await self.prepare(ctx, duty, subject, request, asked_at=asked_at)
        if "web" not in data:
            current.pop("web", None)  # Asked for before writers could search.
        if "section" not in data:
            current.pop("section", None)  # Asked for before sections followed the outline.
        if _asked(current) != _asked(data):
            raise LearningConflict(int(str(current.get("chapter_version", 1))))
        if duty == "learning.write":
            output = await self.resolve_section(ctx, current, output)
        validate_output(duty, subject, current, output)
        key = UUID(str(subject[DUTIES[duty].subject_key]))
        draft_id: UUID | None = None
        previous = request.get("previous_id")
        if duty == "learning.outline":
            chapter = await self.library.content.get_chapter(ctx, key)
            outline: JsonObject = {"parts": output["parts"], "missing": output.get("missing", [])}
            if "sources" in chapter.outline:
                outline["sources"] = deepcopy(chapter.outline["sources"])
            saved = await self.library.content.save_chapter(
                ctx,
                replace(chapter, outline=outline),
                self.library.now(),
                expected=int(str(current["chapter_version"])),
            )
            draft_id = saved.id
        elif duty == "learning.write":
            section = await self.library.write_section(
                ctx,
                key,
                int(str(current["idx"])),
                str(output["title"]),
                await self._keep_found(ctx, UUID(str(current["space_id"])), output),
                author,
                expected_chapter=int(str(current["chapter_version"])),
                replaces=(UUID(str(request["section_id"])), int(str(current["section_revision"])))
                if request.get("section_id")
                else None,
            )
            draft_id = section.id
        elif duty == "learning.questions":
            node = output.get("node_id")
            question = await self.exams.add_question(
                ctx,
                UUID(str(current["book_id"])),
                int(str(current["chapter_idx"])),
                str(output["type"]),
                cast(JsonObject, output["body"]),
                output["answer"],
                node_id=UUID(str(node)) if node else None,
                hints=tuple(cast(list[str], output.get("hints", []))),
                explain=str(output.get("explain", "")),
                source={"by": author[:80], **({"replaces": previous} if previous else {})},
            )
            draft_id = question.id
        elif duty == "learning.rewrite":
            # Older whole-section snapshots carry only section_version.
            revision = current.get("section_revision")
            edit = await self.marks.suggest(
                ctx,
                key,
                int(str(output["block_idx"])),
                str(output["edited"]),
                expected_revision=int(str(revision)) if revision is not None else None,
                expected_version=int(str(current["section_version"])),
                source=f"agent:{author}"[:80],
                reason=str(output.get("reason", "")),
            )
            draft_id = edit.id
            for option in cast(list[JsonObject], output.get("alternatives", [])):
                # The first version is saved. An unusable extra one must not fail the task.
                with suppress(InvalidLearning, LearningConflict):
                    await self.marks.suggest(
                        ctx,
                        key,
                        int(str(output["block_idx"])),
                        str(option["edited"]),
                        expected_revision=int(str(revision)) if revision is not None else None,
                        expected_version=int(str(current["section_version"])),
                        source=f"agent:{author}"[:80],
                        reason=str(option.get("reason", "")),
                    )
            for other in cast(list[JsonObject], output.get("others", [])):
                with suppress(InvalidLearning, LearningConflict):
                    await self.marks.suggest(
                        ctx,
                        key,
                        int(str(other["block_idx"])),
                        str(other["edited"]),
                        expected_version=int(str(current["section_version"])),
                        source=f"agent:{author}"[:80],
                        reason=str(other.get("reason", "")),
                    )
        elif duty == "learning.feynman.check":
            await self.exams.practice.coach_check(
                ctx,
                key,
                int(str(output["attempt"])),
                str(current["text"]),
                cast(list[JsonObject], output["rings"]),
            )
            draft_id = key
        elif duty == "learning.interview":
            await self.exams.practice.coach_turn(
                ctx,
                key,
                int(str(output["turn"])),
                str(current["text"]),
                cast(list[int], output["covered"]),
                str(output.get("follow_up", "")),
            )
            draft_id = key
        elif duty == "learning.grade":
            await self.exams.apply_review(ctx, key, current, output, author)
            draft_id = key
        elif duty == "learning.visual":
            visual = await self.visuals.propose(
                ctx,
                key,
                str(
                    place["key"]
                    if isinstance(place := current.get("place"), dict)
                    else output["key"]
                ),
                str(output["title"]),
                cast(VisualKind, output["kind"]),
                cast(JsonObject, output["spec"]),
                cast(JsonObject, output["explanation"]),
                node_ids=tuple(UUID(n) for n in cast(list[str], output.get("node_ids", []))),
                executor=author,
                previous=await self.visuals.store.get_visual(ctx, UUID(str(previous)))
                if previous
                else None,
            )
            draft_id = visual.id
        elif duty == "learning.voice":
            title = str(output.get("title", "")).strip() or str(current["section_title"])
            lesson = await self.visuals.save_lesson(ctx, key, title[:80], output["beats"])
            draft_id = lesson.id
        # Extraction and review have no separate draft state in the domain tables.
        # Keep their proposals in the duty task instead of auto-applying links or publishing.
        return {
            "status": "draft",
            "duty": duty,
            "draft_id": str(draft_id) if draft_id else None,
            "result": output,
        }


class LearningDuties(LearningDrafts):
    def __init__(self, database: Database, clock: Clock, ids: IdSource) -> None:
        content = PostgresContentStore(database)
        web = PostgresLearningStore(database)
        practice = Practice(PostgresPracticeStore(database), web, ids, clock.now)
        super().__init__(
            Library(content, web, ids, clock.now),
            Exams(PostgresExamStore(database), content, practice, ids, clock.now),
            Marks(PostgresMarkStore(database), content, ids, clock.now),
            Visuals(PostgresVisualStore(database), web, ids, clock.now),
            PostgresBotStore(database, PostgresEventLog(database, clock)),
            PostgresDutyStore(database),
            PostgresWorkspaceStore(database),
            PostgresPaperStore(database, PostgresEventLog(database, clock)),
        )
