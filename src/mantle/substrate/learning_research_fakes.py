"""In-memory research snapshots backed by the learner's ordinary private sources."""

from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .learning_fakes import InMemoryLearningStore
from .learning_protocol import SOURCE_TEXT_LIMIT, LearningConflict, LearningNotFound, Source
from .learning_research_protocol import LIMIT, Kind, Material, Origin, snapshot


def _eligible(item: Material) -> bool:
    if item.kind == "doc":
        return item.onboarding and item.snapshot_version_id is not None
    return item.kind == "finding" and item.snapshot_version_id is None


class InMemoryLearningResearchStore:
    def __init__(self, web: InMemoryLearningStore) -> None:
        self.web = web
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
