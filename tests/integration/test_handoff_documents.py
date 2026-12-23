"""Both stores keep handoff documents whole and to their owner (0107)."""

from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest
from test_task_store import ALICE, BOB, World
from test_task_store import task_db as task_db
from test_task_store import world as world

from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.handoff_documents import PostgresHandoffDocumentStore
from mantle.substrate.handoff_documents_fakes import InMemoryHandoffDocumentStore
from mantle.substrate.handoff_documents_protocol import HandoffDocument, HandoffDocumentStore
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import TaskDraft, TaskNotFound


@pytest.fixture
def documents(world: World, request: pytest.FixtureRequest) -> HandoffDocumentStore:
    if isinstance(world.tasks, PostgresTaskStore):
        database: Database = request.getfixturevalue("task_db")
        return PostgresHandoffDocumentStore(database)

    async def owns(ctx: TenantContext, task: UUID) -> bool:
        return await world.tasks.get(ctx, task) is not None

    return InMemoryHandoffDocumentStore(owns)


async def test_documents_belong_to_one_task_of_one_person(
    world: World, documents: HandoffDocumentStore
) -> None:
    bot, task = await world.bot(ALICE, "helper"), world.id()
    await world.tasks.create(ALICE, TaskDraft(task, bot, "work", {}), world.clock.now())
    now = world.clock.now()
    body = "全文 <b>&\n" * 9000
    first = HandoffDocument(world.id(), task, "方案", body, "untrusted", now)
    second = HandoffDocument(world.id(), task, "补丁", "+x", "internal", now + timedelta(seconds=1))
    for document in (second, first):
        await documents.add(ALICE, document)
    assert await documents.of_task(ALICE, task) == [first, second]
    assert await documents.get(ALICE, first.id) == first
    assert await documents.get(BOB, first.id) is None
    assert await documents.of_task(BOB, task) == []
    with pytest.raises(TaskNotFound):
        await documents.add(BOB, replace(first, id=world.id()))
    with pytest.raises(TaskNotFound):
        await documents.add(ALICE, replace(first, id=world.id(), task_id=world.id()))
    for bad in ({"body": ""}, {"name": "x" * 201}, {"body": "\x00"}, {"trust": "trusted"}):
        with pytest.raises(ValueError):
            replace(first, **bad)  # type: ignore[arg-type]
