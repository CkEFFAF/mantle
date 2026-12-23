"""L-15. User-selected research snapshots enter a private learning space only."""

from uuid import UUID

from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.substrate.learning_protocol import InvalidLearning, Source
from mantle.substrate.learning_research_protocol import (
    ChapterRef,
    Kind,
    LearningResearchStore,
    Material,
    Origin,
)


class ResearchSources:
    def __init__(self, store: LearningResearchStore, clock: Clock, ids: IdSource) -> None:
        self.store, self.clock, self.ids = store, clock, ids

    async def materials(self, ctx: TenantContext, project_id: str) -> list[Material]:
        return await self.store.materials(ctx, project_id)

    async def origins(self, ctx: TenantContext, space_id: UUID) -> list[Origin]:
        return await self.store.origins(ctx, space_id)

    async def chapters(
        self, ctx: TenantContext, project_id: str, kind: Kind, key: UUID
    ) -> list[ChapterRef]:
        return await self.store.chapters(ctx, project_id, kind, key)

    async def capture(
        self,
        ctx: TenantContext,
        *,
        space_id: UUID,
        project_id: str,
        kind: Kind,
        key: UUID,
        revision: int,
        snapshot_version_id: UUID | None,
    ) -> Source:
        """Require a document version even when the research catalogue revision did not change."""
        if (kind == "doc") != (snapshot_version_id is not None):
            raise InvalidLearning("snapshot_version_id")
        return await self.store.import_source(
            ctx,
            project_id,
            kind,
            key,
            revision,
            space_id,
            self.ids(),
            self.clock.now(),
            snapshot_version_id=snapshot_version_id,
        )
