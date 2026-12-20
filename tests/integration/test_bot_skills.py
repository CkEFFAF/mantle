"""A bot edit, skill grants and its sealed reversal share one transaction."""

from collections.abc import Iterator
from dataclasses import replace

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from research_fixtures import uid
from test_task_store import ALICE, BOB
from test_task_store import task_db as task_db

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.protocol import JsonObject
from mantle.gateway.skills import BUILTINS
from mantle.substrate.action_restore import restore
from mantle.substrate.actions import PostgresActionStore
from mantle.substrate.actions_protocol import Action, ActionUnavailable
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotChanges, BotConflict, BotDraft
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.memory_writer import PostgresMemoryWriterStore
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.skills import PostgresSkillStore
from mantle.substrate.skills_fakes import InMemorySkillStore
from mantle.substrate.skills_protocol import InvalidSkill, Skill, SkillBinding, SkillNotFound

PERSONAL = Skill(uid(2521), "weekly", "summarise", "private-instructions")
DRAFT = BotDraft(uid(2523), "helper", "Helper", "#4f46e5", sample_template())
MOUNTS = (SkillBinding(builtin="mantle-research"), SkillBinding(PERSONAL.id, pinned=True))


@pytest.fixture
def cleanup_skills(migrated_database: DatabaseUrls) -> Iterator[None]:
    yield
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute(
            "DELETE FROM public.action_log WHERE owner_id=%s AND target->>'id'=%s",
            (ALICE.user_id, str(DRAFT.id)),
        )
        conn.execute(
            "DELETE FROM public.bot_skills WHERE owner_id=%s AND bot_id=%s",
            (ALICE.user_id, DRAFT.id),
        )
        conn.execute(
            "DELETE FROM public.skills WHERE owner_id IN (%s,%s) AND id IN (%s,%s)",
            (ALICE.user_id, BOB.user_id, PERSONAL.id, uid(2522)),
        )


@pytest.fixture(params=["fake", pytest.param("postgres", marks=pytest.mark.integration)])
def backend(request: pytest.FixtureRequest) -> Database | None:
    if request.param == "fake":
        return None
    database: Database = request.getfixturevalue("task_db")
    request.getfixturevalue("cleanup_skills")
    return database


async def test_atomic_owner_only_mounts(backend: Database | None) -> None:
    clock = FakeClock(SystemClock().now())
    now = clock.now()
    skills: PostgresSkillStore | InMemorySkillStore
    bots: PostgresBotStore | InMemoryBotStore
    if backend is not None:
        db = backend
        pg = PostgresSkillStore(db, BUILTINS)
        skills = pg
        bots = PostgresBotStore(db, PostgresEventLog(db, clock), skills=pg)
    else:
        fake = InMemorySkillStore(BUILTINS)
        skills = fake
        bots = InMemoryBotStore(InMemoryEventLog(clock), skills=fake)
    original = await bots.create(ALICE, DRAFT, now)
    await skills.save(ALICE, PERSONAL, now)
    await skills.save(BOB, replace(PERSONAL, id=uid(2522)), now)
    with pytest.raises(SkillNotFound):
        await bots.update(
            ALICE,
            original.id,
            BotChanges(name="changed", skills=(*MOUNTS, SkillBinding(uid(2522)))),
            1,
            now,
        )
    with pytest.raises(InvalidSkill):
        await bots.update(ALICE, original.id, BotChanges(skills=MOUNTS * 2), 1, now)
    assert await bots.get(ALICE, original.id) == original
    assert not await skills.bindings(ALICE, original.id)
    updated = await bots.update(
        ALICE, original.id, BotChanges(name="Report", skills=MOUNTS), 1, now
    )
    assert updated.version == 2 and updated.skills == MOUNTS
    assert await bots.list_bots(ALICE) == [updated]
    assert await bots.get(BOB, original.id) is None
    with pytest.raises(BotConflict):
        await bots.update(ALICE, original.id, BotChanges(skills=()), 1, now)
    assert await skills.bindings(ALICE, original.id) == MOUNTS
    renamed = await bots.update(ALICE, original.id, BotChanges(name="Report writer"), 2, now)
    assert renamed.skills == MOUNTS and renamed.version == 3
    assert await bots.get(ALICE, original.id) == renamed


@pytest.mark.integration
@pytest.mark.parametrize("edited", [True, False])
async def test_undo_of_skill_detach_requires_same_skill_versions(
    task_db: Database, cleanup_skills: object, edited: bool
) -> None:
    clock = FakeClock(SystemClock().now())
    now = clock.now()
    db = task_db
    db.action_ids = UUID7Source(clock)
    skills = PostgresSkillStore(db, BUILTINS)
    events = PostgresEventLog(db, clock)
    bots = PostgresBotStore(db, events, skills=skills)
    log = PostgresActionStore(db)
    writer = PostgresMemoryWriterStore(db, events, UUID7Source(clock))

    async def apply(row: Action, inverse: JsonObject, unit: UnitOfWork) -> None:
        await restore(db, ALICE, row, inverse, unit, clock, writer, skills=skills)

    bot = await bots.create(ALICE, DRAFT, now)
    current = await skills.save(ALICE, PERSONAL, now)
    await bots.update(ALICE, bot.id, BotChanges(skills=MOUNTS), 1, now)
    detached = await bots.update(ALICE, bot.id, BotChanges(skills=(), name="detached"), 2, now)
    rows = await log.page(ALICE, scope=bot.scope_id, actor=None, before=None, limit=10)
    assert len(rows) == 2 and all(entry.undoable and entry.sensitive for entry in rows)
    removal = next(entry for entry in rows if entry.after_version == 3)
    async with db.tenant_transaction(ALICE) as conn:
        sealed = await conn.fetchval("SELECT undo FROM public.action_log WHERE id=$1", removal.id)
        assert set(sealed) == {"kid", "sealed"} and str(PERSONAL.id) not in str(sealed)
    if edited:
        await skills.save(ALICE, replace(current, body="different"), now, expected=1)
        with pytest.raises(ActionUnavailable):
            await log.undo(ALICE, removal.id, now, apply)
        assert await bots.get(ALICE, bot.id) == detached
        assert not await skills.bindings(ALICE, bot.id)
    else:
        await log.undo(ALICE, removal.id, now, apply)
        restored = await bots.get(ALICE, bot.id)
        assert (
            restored
            and restored.version == 4
            and restored.name == bot.name
            and restored.skills == MOUNTS
        )
