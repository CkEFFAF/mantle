"""In-memory research snapshots backed by the learner's ordinary private sources."""

from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .learning_content_fakes import InMemoryContentStore
from .learning_content_protocol import Chapter, Section
from .learning_fakes import InMemoryLearningStore
from .learning_protocol import SOURCE_TEXT_LIMIT, LearningConflict, LearningNotFound, Source
from .learning_research_protocol import (
    CHAPTER_LIMIT,
    LIMIT,
    ChapterRef,
    Kind,
    Material,
    Origin,
    snapshot,
)


def _eligible(item: Material) -> bool:
    if item.kind == "doc":
        return item.onboarding and item.snapshot_version_id is not None
    return item.kind == "finding" and item.snapshot_version_id is None


def _references(chapter: Chapter, sections: list[Section]) -> set[str]:
    snapshot_refs = (chapter.finalized_snapshot or {}).get("sections")
    if not isinstance(snapshot_refs, list) or len(snapshot_refs) != len(sections):
        return set()
    found: set[str] = set()
    for ref, section in zip(snapshot_refs, sections, strict=True):
        if (
            not isinstance(ref, dict)
            or ref.get("id") != str(section.id)
            or ref.get("revision") != section.revision
        ):
            return set()
        for block in section.blocks:
            sentences = block.get("s")
            if block.get("t") != "p" or not isinstance(sentences, list):
                continue
            for sentence in sentences:
                cite = sentence.get("cite") if isinstance(sentence, dict) else None
                if isinstance(cite, dict) and cite.get("kind") in ("source", "research"):
                    source_id = cite.get("source_id")
                    if isinstance(source_id, str):
                        found.add(source_id)
    return found


class InMemoryLearningResearchStore:
    def __init__(
        self, web: InMemoryLearningStore, content: InMemoryContentStore | None = None
    ) -> None:
        self.web = web
        self.content = content if content is not None else InMemoryContentStore()
        self.projects: set[tuple[UUID, str]] = set()
        # Only visible, valid file snapshots and confirmed findings are seeded.
        self.items: dict[tuple[UUID, str, Kind, UUID], tuple[Material, str]] = {}
        self._origins: dict[tuple[UUID, UUID], tuple[str, Material]] = {}

    async def materials(self, ctx: TenantContext, project_id: str) -> list[Material]:
        if (ctx.user_id, project_id) not in self.projects:
            raise LearningNotFound
        found = [
            item
            for (owner, project, kind, key), (item, text) in self.items.items()
            if owner == ctx.user_id
            and project == project_id
            and (kind, key) == (item.kind, item.key)
            and _eligible(item)
            and 1 <= len(item.title.strip()) <= 200
            and text.strip()
            and len(text) <= SOURCE_TEXT_LIMIT
        ]
        return sorted(found, key=lambda x: (not x.onboarding, x.title, x.key))[:LIMIT]

    async def chapters(
        self, ctx: TenantContext, project_id: str, kind: Kind, key: UUID
    ) -> list[ChapterRef]:
        item = self.items.get((ctx.user_id, project_id, kind, key))
        if (
            (ctx.user_id, project_id) not in self.projects
            or item is None
            or (item[0].kind, item[0].key) != (kind, key)
            or not _eligible(item[0])
            or not item[1].strip()
            or len(item[1]) > SOURCE_TEXT_LIMIT
        ):
            raise LearningNotFound
        sources = []
        for source in await self.web.sources(ctx):
            entry = self._origins.get((ctx.user_id, source.id))
            if (
                entry
                and source.kind == "research"
                and (entry[0], entry[1].kind, entry[1].key) == (project_id, kind, key)
            ):
                sources.append((source, entry[1].revision))
        result = []
        for book in await self.content.books(ctx):
            if book.status == "archived":
                continue
            imports = [(s.id, rev) for s, rev in sources if s.space_id == book.space_id]
            if not imports:
                continue
            for chapter in await self.content.chapters(ctx, book.id):
                if chapter.status != "final":
                    continue
                cited = _references(chapter, await self.content.sections(ctx, chapter.id))
                for source_id, revision in imports:
                    if str(source_id) in cited:
                        result.append(
                            ChapterRef(
                                book.id,
                                book.title,
                                chapter.id,
                                chapter.idx,
                                chapter.title,
                                source_id,
                                revision,
                            )
                        )
                        if len(result) == CHAPTER_LIMIT:
                            return result
                        break
        return result

    async def import_source(
        self,
        ctx: TenantContext,
        project_id: str,
        kind: Kind,
        key: UUID,
        revision: int,
        space_id: UUID,
        source_id: UUID,
        now: datetime,
        *,
        snapshot_version_id: UUID | None = None,
    ) -> Source:
        if (ctx.user_id, project_id) not in self.projects or (
            ctx.user_id,
            space_id,
        ) not in self.web._spaces:
            raise LearningNotFound
        item = self.items.get((ctx.user_id, project_id, kind, key))
        if item is None or (item[0].kind, item[0].key) != (kind, key) or not _eligible(item[0]):
            raise LearningNotFound
        material, text = item
        source = snapshot(material, text, revision, snapshot_version_id, space_id, source_id)
        if (ctx.user_id, source_id) in self.web._sources:
            raise LearningConflict(1)
        saved = await self.web.add_source(ctx, source, now)
        self._origins[ctx.user_id, source_id] = project_id, material
        return saved

    async def origins(self, ctx: TenantContext, space_id: UUID) -> list[Origin]:
        if (ctx.user_id, space_id) not in self.web._spaces:
            raise LearningNotFound
        found = []
        for source in await self.web.sources(ctx, space_id):
            entry = self._origins.get((ctx.user_id, source.id))
            if entry is None:
                continue
            project, material = entry
            live = self.items.get((ctx.user_id, project, material.kind, material.key))
            current = None
            if (
                (ctx.user_id, project) in self.projects
                and live
                and _eligible(live[0])
                and live[1].strip()
                and len(live[1]) <= SOURCE_TEXT_LIMIT
            ):
                current = live[0]
            updated = current is not None and (
                current.revision != material.revision
                or current.snapshot_version_id != material.snapshot_version_id
            )
            found.append(
                Origin(
                    source.id,
                    project,
                    material.kind,
                    material.key,
                    material.revision,
                    current.revision if current else None,
                    updated,
                )
            )
        return found[:LIMIT]
