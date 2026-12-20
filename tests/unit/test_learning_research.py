"""L-15: private imports do not change the project or start extraction."""

from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.learning.research import ResearchSources
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    Source,
    Space,
)
from mantle.substrate.learning_research_fakes import InMemoryLearningResearchStore
from mantle.substrate.learning_research_protocol import Material

ME = TenantContext(UUID(int=31))
OTHER = TenantContext(UUID(int=32))
PROJECT = f"user:{ME.user_id}/domain:research/project:optics"
SPACE = UUID(int=33)
DOC = Material("doc", UUID(int=34), "实验室入门", 3, True, UUID(int=35))
FINDING = Material("finding", UUID(int=36), "仪器偏差", 5, False)


async def world() -> tuple[ResearchSources, InMemoryLearningResearchStore, FakeClock]:
    clock = FakeClock()
    store = InMemoryLearningResearchStore(InMemoryLearningStore())
    await store.web.save_space(ME, Space(SPACE, "光学", "research"), clock.now())
    store.projects.add((ME.user_id, PROJECT))
    for item in (DOC, FINDING):
        store.items[ME.user_id, PROJECT, item.kind, item.key] = item, "内容 " + item.title
    numbers = iter(range(40, 60))
    return ResearchSources(store, clock, lambda: UUID(int=next(numbers))), store, clock


async def copy(service: ResearchSources, ctx: TenantContext, item: Material) -> Source:
    return await service.capture(
        ctx,
        project_id=PROJECT,
        space_id=SPACE,
        kind=item.kind,
        key=item.key,
        revision=item.revision,
        snapshot_version_id=item.snapshot_version_id,
    )


@pytest.mark.parametrize("item", [DOC, FINDING])
async def test_capture_pins_the_approved_version(item: Material) -> None:
    service, store, clock = await world()
    clock.advance(timedelta(hours=1))
    assert await service.materials(ME, PROJECT) == [DOC, FINDING]
    source = await copy(service, ME, item)
    assert source.id == UUID(int=40) and source.created_at == clock.now()
    assert source.kind == "research" and source.space_id == SPACE and source.status == "ready"
    assert not source.added_nodes and not source.added_links
    assert await service.chapters(ME, PROJECT, item.kind, item.key) == []
    with pytest.raises(LearningConflict):
        await copy(service, ME, item)
    changed = replace(item, revision=item.revision + 1)
    store.items[ME.user_id, PROJECT, item.kind, item.key] = changed, "新修订"
    with pytest.raises(LearningConflict):
        await copy(service, ME, item)
    (origin,) = await service.origins(ME, SPACE)
    assert origin.updated and origin.revision == item.revision
    assert origin.current_revision == changed.revision
    assert (await store.web.get_source(ME, source.id)).text == "内容 " + item.title
    store.projects.clear()
    (origin,) = await service.origins(ME, SPACE)
    assert origin.current_revision is None
    with pytest.raises(LearningNotFound):
        await copy(service, ME, changed)


async def test_only_eligible_snapshot_types_and_owners_can_import() -> None:
    service, _, _ = await world()
    for invalid in (
        replace(DOC, snapshot_version_id=None),
        replace(FINDING, snapshot_version_id=DOC.snapshot_version_id),
    ):
        with pytest.raises(InvalidLearning):
            await copy(service, ME, invalid)
    with pytest.raises(LearningConflict):
        await copy(service, ME, replace(DOC, snapshot_version_id=UUID(int=123)))
    assert await service.origins(ME, SPACE) == []
    with pytest.raises(LearningNotFound):
        await service.materials(OTHER, PROJECT)
    with pytest.raises(LearningNotFound):
        await service.chapters(OTHER, PROJECT, DOC.kind, DOC.key)
    with pytest.raises(LearningNotFound):
        await service.origins(OTHER, SPACE)
    with pytest.raises(LearningNotFound):
        await copy(service, OTHER, DOC)
