"""A learning plan led by a bot: what it read, the points it found and the outline (0020).

The bot chooses the sources. Nothing reaches the learner's data until they apply the plan. Web
excerpts are what the agent copied; paper excerpts are read from the paper by the server.
"""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Annotated, Literal, cast
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.learning_content_protocol import (
    Book,
    Chapter,
    ContentStore,
    Depth,
    Goal,
)
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    LearningStore,
    LinkType,
    Membership,
    web_url,
)
from mantle.substrate.papers_protocol import PaperNotFound, PaperStore

from .sources import ProposedLink, ProposedNode, Sources

EXCERPT = 2500
"""Writing reads this much of one source, so a longer excerpt would never be used."""
MAX_SOURCES, MAX_CHAPTERS = 12, 12


class _Part(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


type _Key = Annotated[str, Field(pattern=r"^[a-z][a-z0-9]{0,15}$")]
type _Id = Annotated[str, Field(pattern=r"^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$")]
type _Label = Annotated[str, Field(min_length=1, max_length=60, pattern=r"\S")]


class PlanSource(_Part):
    key: _Key
    title: str = Field(min_length=1, max_length=200, pattern=r"\S")
    url: str = Field(default="", max_length=2000)
    paper_id: _Id | None = None
    anchors: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(
        default_factory=list, max_length=8
    )
    source_id: _Id | None = None
    excerpt: str = Field(default="", max_length=EXCERPT)
    why: str = Field(default="", max_length=200)


class PlanNode(_Part):
    label: _Label
    sense: str = Field(default="", max_length=80)
    gist: str = Field(default="", max_length=400)
    aliases: list[_Label] = Field(default_factory=list, max_length=8)


class PlanLink(_Part):
    src: _Label
    dst: _Label
    type: LinkType
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    reason: str = Field(default="", max_length=200)
    source: _Key
    quote: str = Field(min_length=1, max_length=120, pattern=r"\S")


class PlanPart(_Part):
    kind: Literal["pre", "cause", "part", "ana", "con", "ex"]
    heading: _Label
    labels: list[_Label] = Field(min_length=1, max_length=6)


class PlanChapter(_Part):
    title: str = Field(min_length=1, max_length=80, pattern=r"\S")
    trunk: _Label
    parts: list[PlanPart] = Field(min_length=1, max_length=6)
    missing: list[_Label] = Field(default_factory=list, max_length=6)
    sources: list[_Key] = Field(default_factory=list, max_length=6)


class Plan(_Part):
    space_id: _Id
    title: str = Field(min_length=1, max_length=80, pattern=r"\S")
    summary: str = Field(default="", max_length=600)
    sources: list[PlanSource] = Field(max_length=MAX_SOURCES)
    nodes: list[PlanNode] = Field(min_length=1, max_length=40)
    links: list[PlanLink] = Field(max_length=60)
    chapters: list[PlanChapter] = Field(min_length=1, max_length=MAX_CHAPTERS)


def read_plan(raw: object) -> Plan:
    """The message names the first wrong field, never its value."""
    try:
        return Plan.model_validate(raw)
    except ValidationError as error:
        where = ".".join(str(part) for part in error.errors(include_input=False)[0]["loc"])
        raise InvalidLearning(where[:200] or "plan") from None


def _quotes(plan: Plan, texts: dict[str, str]) -> None:
    for i, link in enumerate(plan.links):
        if link.source in texts and link.quote not in texts[link.source]:
            raise InvalidLearning(f"links.{i}.quote")


def check_plan(raw: object, *, web: bool, own: dict[str, str]) -> Plan:
    """``own`` is the text of the space's materials the bot was given, by id."""
    plan = read_plan(raw)
    keys = [s.key for s in plan.sources]
    names = {n.label for n in plan.nodes}
    if len(set(keys)) != len(keys):
        raise InvalidLearning("sources.key")
    if len(names) != len(plan.nodes):
        raise InvalidLearning("nodes.label")
    texts: dict[str, str] = {}
    for i, source in enumerate(plan.sources):
        at = f"sources.{i}"
        if sum((bool(source.url), source.paper_id is not None, source.source_id is not None)) != 1:
            raise InvalidLearning(at)
        if source.url:
            if not web:
                raise InvalidLearning(f"{at}.url")
            web_url(source.url)
            if not source.excerpt.strip():
                raise InvalidLearning(f"{at}.excerpt")
            texts[source.key] = source.excerpt
        elif source.paper_id is not None:
            if not source.anchors:
                raise InvalidLearning(f"{at}.anchors")
        elif source.source_id not in own:
            raise InvalidLearning(f"{at}.source_id")
        else:
            texts[source.key] = own[source.source_id]
    for i, link in enumerate(plan.links):
        if link.src not in names or link.dst not in names or link.src == link.dst:
            raise InvalidLearning(f"links.{i}")
        if link.source not in keys:
            raise InvalidLearning(f"links.{i}.source")
    trunks = [c.trunk for c in plan.chapters]
    if len(set(trunks)) != len(trunks):
        raise InvalidLearning("chapters.trunk")
    for i, chapter in enumerate(plan.chapters):
        if not {chapter.trunk, *(name for p in chapter.parts for name in p.labels)} <= names:
            raise InvalidLearning(f"chapters.{i}.labels")
        if not set(chapter.sources) <= set(keys):
            raise InvalidLearning(f"chapters.{i}.sources")
    _quotes(plan, texts)
    return plan


async def paper_passages(
    papers: PaperStore | None, ctx: TenantContext, sources: list[PlanSource]
) -> list[PlanSource]:
    """Take the named passages from the learner's own papers instead of the agent's copy."""
    filled: list[PlanSource] = []
    for i, source in enumerate(sources):
        if source.paper_id is not None:
            if papers is None:
                raise InvalidLearning(f"sources.{i}.paper_id")
            try:
                blocks = await papers.find_blocks(ctx, UUID(source.paper_id), tuple(source.anchors))
            except PaperNotFound:
                raise InvalidLearning(f"sources.{i}.paper_id") from None
            if {b.anchor for b in blocks} != set(source.anchors):
                raise InvalidLearning(f"sources.{i}.anchors")
            text = "\n\n".join(b.latex or b.text or b.caption for b in blocks)[:EXCERPT]
            if not text.strip():
                raise InvalidLearning(f"sources.{i}.anchors")
            source = source.model_copy(update={"excerpt": text})
        filled.append(source)
    return filled


async def with_paper_text(papers: PaperStore | None, ctx: TenantContext, plan: Plan) -> Plan:
    filled = await paper_passages(papers, ctx, plan.sources)
    _quotes(plan, {s.key: s.excerpt for s in filled if s.paper_id is not None})
    return plan.model_copy(update={"sources": filled})


def check_found(sources: list[PlanSource]) -> dict[str, str | None]:
    """What each source a writer found says, by key; ``None`` until its paper has been read."""
    texts: dict[str, str | None] = {}
    for i, source in enumerate(sources):
        at = f"found.{i}"
        if source.key in texts:
            raise InvalidLearning(f"{at}.key")
        if source.source_id is not None or bool(source.url) == (source.paper_id is not None):
            raise InvalidLearning(at)
        if source.url:
            web_url(source.url)
            if not source.excerpt.strip():
                raise InvalidLearning(f"{at}.excerpt")
        elif not source.anchors:
            raise InvalidLearning(f"{at}.anchors")
        texts[source.key] = source.excerpt or None
    return texts


class Plans:
    def __init__(
        self,
        web: LearningStore,
        content: ContentStore,
        ids: Callable[[], UUID],
        now: Callable[[], datetime],
    ) -> None:
        self.web, self.content, self._ids, self._now = web, content, ids, now
        self.sources = Sources(web, ids, now)

    async def _source(self, ctx: TenantContext, space_id: UUID, item: PlanSource) -> UUID:
        if item.source_id is not None:
            return (await self.web.get_source(ctx, UUID(item.source_id))).id
        return await self.sources.keep(
            ctx, space_id, item.title, item.excerpt, url=item.url, paper_id=item.paper_id
        )

    async def apply(
        self,
        ctx: TenantContext,
        book_id: UUID,
        raw: object,
        *,
        goal: Goal,
        depth: Depth,
        drop_sources: frozenset[str] = frozenset(),
        drop_chapters: frozenset[int] = frozenset(),
    ) -> tuple[Book, list[Chapter]]:
        """Write the plan down. ``book_id`` is the plan's own id: repeating it adds nothing."""
        plan = read_plan(raw)
        chosen = [c for i, c in enumerate(plan.chapters) if i not in drop_chapters]
        if (
            not chosen
            or not drop_chapters <= set(range(len(plan.chapters)))
            or not drop_sources <= {s.key for s in plan.sources}
        ):
            raise InvalidLearning("chapters")
        space_id = UUID(plan.space_id)
        if not any(s.id == space_id for s in await self.web.spaces(ctx)):
            raise LearningNotFound
        try:
            if (await self.content.get_book(ctx, book_id)).status == "archived":
                raise LearningConflict(1)
        except LearningNotFound:
            pass

        kept = [s for s in plan.sources if s.key not in drop_sources]
        saved = {s.key: await self._source(ctx, space_id, s) for s in kept}
        used = {c.trunk for c in chosen} | {n for c in chosen for p in c.parts for n in p.labels}
        nodes = [
            ProposedNode(n.label, n.sense, n.gist, tuple(n.aliases))
            for n in plan.nodes
            if n.label in used
        ]
        await self.sources.apply(ctx, None, space_id, nodes, [])
        for key, source_id in saved.items():
            links = [
                ProposedLink(x.src, x.dst, x.type, x.confidence, x.reason, x.quote)
                for x in plan.links
                if x.source == key and {x.src, x.dst} <= used
            ]
            if links:
                # Links stay suggestions: the learner approved an outline, not each relation.
                await self.sources.apply(ctx, source_id, space_id, [], links, allow_auto=False)

        labels = await self._join(ctx, space_id, nodes, {c.trunk for c in chosen})
        return await self._book(ctx, book_id, plan, chosen, labels, saved, goal, depth)

    async def _join(
        self, ctx: TenantContext, space_id: UUID, nodes: list[ProposedNode], trunks: set[str]
    ) -> dict[str, UUID]:
        """Every point of the outline belongs to the space, each chapter's subject as a trunk."""
        named: dict[str, UUID] = {}
        exact: dict[tuple[str, str], UUID] = {}
        for node in await self.web.nodes(ctx):
            exact[node.label.casefold(), node.sense] = node.id
            for name in (node.label, *node.aliases):
                named.setdefault(name.casefold(), node.id)
        members = {m.node_id: m for m in await self.web.memberships(ctx, space_id)}
        labels: dict[str, UUID] = {}
        for item in nodes:
            name = item.label.strip().casefold()
            found = exact.get((name, item.sense.strip())) or named.get(name)
            if found is None:
                raise InvalidLearning("nodes.label")
            labels[item.label] = found
            member = members.get(found)
            if member is None:
                member = Membership(space_id, found)
            elif member.role == "trunk" or item.label not in trunks:
                continue
            if item.label in trunks:
                member = replace(member, role="trunk")
            members[found] = await self.web.set_membership(ctx, member, self._now())
        return labels

    async def _book(
        self,
        ctx: TenantContext,
        book_id: UUID,
        plan: Plan,
        chosen: list[PlanChapter],
        labels: dict[str, UUID],
        saved: dict[str, UUID],
        goal: Goal,
        depth: Depth,
    ) -> tuple[Book, list[Chapter]]:
        now = self._now()
        try:
            book = await self.content.get_book(ctx, book_id)
        except LearningNotFound:
            draft = Book(
                book_id, UUID(plan.space_id), plan.title.strip(), goal, depth, plan.summary[:400]
            )
            book = await self.content.save_book(ctx, draft, now)
        there = {c.idx: c for c in await self.content.chapters(ctx, book_id)}
        for idx, chapter in enumerate(chosen):
            if idx in there:
                continue
            points = [labels[chapter.trunk]]
            points += [labels[name] for p in chapter.parts for name in p.labels]
            outline: JsonObject = {
                "parts": [cast(JsonValue, p.model_dump(mode="json")) for p in chapter.parts],
                "missing": list[JsonValue](chapter.missing),
                "sources": [str(saved[key]) for key in chapter.sources if key in saved],
            }
            there[idx] = await self.content.save_chapter(
                ctx,
                Chapter(
                    self._ids(),
                    book_id,
                    idx,
                    chapter.title.strip(),
                    tuple(dict.fromkeys(points))[:20],
                    "queued",
                    outline,
                ),
                now,
            )
        return book, [there[idx] for idx in sorted(there)]
