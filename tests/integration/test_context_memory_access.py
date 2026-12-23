"""W-06. Memory reader checks run on fetched candidates and every replay."""

from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest
from test_memory_readers import BOT, OTHER
from test_memory_readers import roster as roster
from test_memory_store import ALICE_ROOT, OUTSIDER, WRITER, Stores
from test_memory_store import memory_db as memory_db
from test_memory_store import stores as stores

from mantle.core.trust import origin
from mantle.substrate.context_fakes import InMemoryContextSource
from mantle.substrate.context_protocol import ContextSearch, ContextSource
from mantle.substrate.context_source import PostgresContextSource
from mantle.substrate.memory_fakes import InMemoryMemoryStore
from mantle.substrate.memory_protocol import Embedding, MemoryChanges, Readers


@pytest.fixture
def source(stores: Stores, request: pytest.FixtureRequest) -> ContextSource:
    if isinstance(stores.memory, InMemoryMemoryStore):
        return InMemoryContextSource(stores.memory)
    return PostgresContextSource(request.getfixturevalue("memory_db"))


async def test_context_filtered_before_ranking_and_after_reader_revocation(
    source: ContextSource,
    stores: Stores,
    roster: None,
) -> None:
    project = await stores.project()
    now = stores.clock.now()
    public = await stores.remember(
        71111, project, "Cobalt calibration", readers=Readers("bots", (BOT,))
    )
    private = await stores.remember(
        71112, project, "Cobalt value", sensitivity="sensitive", readers=Readers("bots", (BOT,))
    )
    hidden = await stores.remember(71113, project, "Cobalt batch", readers=Readers("none"))
    query = ContextSearch((project,), "Cobalt", now, bot_id=BOT, run_id=UUID(int=333))
    for key in (public, private, hidden):
        await stores.memory.store_embedding(WRITER, key, Embedding("mock", (1.0, 0.0)), now)
    for q in (query, replace(query, text="unrelated", embedding=Embedding("mock", (1.0, 0.0)))):
        (only,) = await source.candidates(WRITER, q)
        assert only.id == public and (only.text_rank or only.vector_rank) == 1
        assert await source.sensitive(WRITER, q) == ((private, project),)
        assert await source.sensitive(OUTSIDER, q) == ()
        assert await source.candidates(OUTSIDER, q) == ()
        denied = replace(q, bot_id=OTHER)
        assert await source.sensitive(WRITER, denied) == ()
        assert await source.candidates(WRITER, denied) == ()

    async def replay():
        return await source.visible_pieces(
            WRITER,
            (public, private, hidden),
            (),
            now,
            include_archived=True,
            bot_id=BOT,
            run_id=query.run_id,
        )

    assert [r.id for r in await replay()] == [public]
    await stores.memory.update(WRITER, public, MemoryChanges(readers=Readers("none")), 1, now)
    assert not await replay()
    assert not await source.candidates(WRITER, query)
    assert len(await source.candidates(WRITER, replace(query, bot_id=None, run_id=None))) == 3
    assert not await source.sensitive(WRITER, replace(query, bot_id=None, run_id=None))


async def test_context_approval_candidates_are_bounded_and_scoped(
    source: ContextSource,
    stores: Stores,
    roster: None,
) -> None:
    project = await stores.project()
    hidden = await stores.project("hidden")
    now = stores.clock.now()
    pin = await stores.remember(71114, project, "Calibration", sensitivity="sensitive")
    foreign = await stores.remember(71115, hidden, "Other", sensitivity="sensitive")
    await stores.remember(
        71116, project, "Other", sensitivity="sensitive", valid_until=now + timedelta(seconds=1)
    )
    profile = await stores.remember(
        71117,
        ALICE_ROOT,
        "Profile",
        "preference",
        sensitivity="sensitive",
        trust="trusted",
        provenance=origin("user", ALICE_ROOT),
        tier="confirmed",
    )
    await stores.remember(
        71118, ALICE_ROOT, "Low confidence", "preference", sensitivity="sensitive", tier="tentative"
    )
    query = ContextSearch((ALICE_ROOT, project), "Other", now + timedelta(seconds=1), bot_id=BOT)
    assert await source.sensitive(WRITER, query) == ()
    assert await source.sensitive(WRITER, query, (pin, foreign), profiles=True) == (
        (pin, project),
        (profile, ALICE_ROOT),
    )
    assert (
        await source.sensitive(WRITER, replace(query, include_personal=False), profiles=True) == ()
    )
    assert await source.sensitive(WRITER, replace(query, until=now), (pin,)) == ()
    assert await source.sensitive(WRITER, replace(query, kinds=("episode",)), (pin,)) == ()
    for i in range(34):
        await stores.remember(71120 + i, project, "Other", sensitivity="sensitive")
    assert len(await source.sensitive(WRITER, query)) == 32
