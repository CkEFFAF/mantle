"""Practice store contract: fake and PostgreSQL (0060)."""

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_practice import PostgresPracticeStore
from mantle.substrate.learning_practice_fakes import InMemoryPracticeStore
from mantle.substrate.learning_practice_protocol import (
    Evidence,
    Feynman,
    Interview,
    PracticeStore,
    ReviewState,
)
from mantle.substrate.learning_protocol import (
    LearningConflict,
    LearningNotFound,
    LearningStore,
    Node,
)

ME, THEM = TenantContext(OWNER), TenantContext(STRANGER)
NOW = datetime(2026, 12, 20, 2, tzinfo=UTC)


def uid(n: int) -> UUID:
    return UUID(int=0x01900000_0000_7000_8000_000000000000 + 60_000 + n)


@pytest.fixture
async def practice_db(
    group_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    try:
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "DELETE FROM public.learn_nodes WHERE owner_id=ANY(%s::uuid[])",
                ([OWNER, STRANGER],),
            )


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> tuple[PracticeStore, LearningStore]:
    if request.param == "postgres":
        db = request.getfixturevalue("practice_db")
        return PostgresPracticeStore(db), PostgresLearningStore(db)
    web = InMemoryLearningStore()
    practice = InMemoryPracticeStore()
    original = web.save_node

    async def save_node(ctx, node, now, *, expected=None):  # type: ignore[no-untyped-def]
        saved = await original(ctx, node, now, expected=expected)
        practice.nodes.add((ctx.user_id, saved.id))
        return saved

    web.save_node = save_node  # type: ignore[method-assign]
    return practice, web


async def test_practice_rows_and_isolation(stores: tuple[PracticeStore, LearningStore]) -> None:
    store, web = stores
    node = await web.save_node(ME, Node(uid(1), "B+ 树"), NOW)
    saved = await store.save_review(
        ME, ReviewState(node.id, 2.4, 5.0, NOW, NOW, 1, 0, ({"rating": 3},))
    )
    again = await store.save_review(ME, replace(saved, reps=2))
    assert again.reps == 2 and [r.node_id for r in await store.reviews(ME)] == [node.id]
    item = await store.save_feynman(
        ME, Feynman(uid(2), node.id, "为什么？", ({"keys": ["B+ 树"]},)), NOW
    )
    with pytest.raises(LearningConflict):
        await store.save_feynman(ME, Feynman(uid(3), node.id, "第二道", ()), NOW)  # one per point
    tried = await store.save_feynman(ME, replace(item, attempts=({"text": "x"},)), NOW, expected=1)
    assert tried.version == 2 and (await store.feynman(ME, node.id)).id == item.id  # type: ignore[union-attr]
    talk = await store.save_interview(
        ME, Interview(uid(4), node.id, "说说", (), ({"q": "说说"},)), NOW
    )
    done = await store.save_interview(
        ME, replace(talk, passed=True, finished_at=NOW), NOW, expected=1
    )
    assert done.passed is True
    await store.add_evidence(ME, Evidence(uid(5), node.id, "feynman_pass", {"x": 1}, NOW))
    assert [e.kind for e in await store.evidence(ME)] == ["feynman_pass"]
    # Another account sees nothing and writes nothing about my points.
    assert await store.reviews(THEM) == [] and await store.evidence(THEM) == []
    assert await store.feynman(THEM, node.id) is None
    for attempt in (
        store.save_review(THEM, ReviewState(node.id)),
        store.get_feynman(THEM, item.id),
        store.save_feynman(THEM, Feynman(uid(6), node.id, "偷", ()), NOW),
        store.get_interview(THEM, talk.id),
        store.save_interview(THEM, Interview(uid(7), node.id, "偷", ()), NOW),
        store.add_evidence(THEM, Evidence(uid(8), node.id, "interview_pass", {}, NOW)),
    ):
        with pytest.raises(LearningNotFound):
            await attempt
