"""0077 personal skills and Bot grants: paired fake and PostgreSQL contracts."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace

import asyncpg
import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from research_fixtures import LATER, NOW, uid
from research_fixtures import ME as ALICE
from research_fixtures import THEM as BOB
from test_group_store import group_db as group_db

from mantle.core.fakes import FakeClock
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.protocol import InvalidUnitOfWork
from mantle.substrate.skills import PostgresSkillStore
from mantle.substrate.skills_fakes import InMemorySkillStore
from mantle.substrate.skills_protocol import (
    InvalidSkill,
    ResolvedSkill,
    Skill,
    SkillBinding,
    SkillConflict,
    SkillNotFound,
    SkillStore,
)

BOT, OTHER, FILE, FILE2, FOLDER, PERSONAL = (uid(n) for n in range(840, 846))
BUILTIN = Skill(
    None, "mantle-example", "Use for examples", "Read the user instructions", source="builtin"
)
CATALOG = {BUILTIN.name: BUILTIN}
DRAFT = Skill(PERSONAL, "read-paper", "Read a paper", "Private text", (FILE2, FILE))
REF = SkillBinding(PERSONAL, pinned=True)
BUILTIN_REF = SkillBinding(builtin=BUILTIN.name)


@dataclass
class World:
    skills: SkillStore
    transactions: Database | InMemoryEventLog


@pytest.fixture
async def pg_skills(group_db: Database, migrated_database: DatabaseUrls) -> AsyncIterator[World]:
    store = PostgresSkillStore(group_db, CATALOG)
    bots = PostgresBotStore(group_db, PostgresEventLog(group_db, FakeClock(NOW)), skills=store)
    for ctx, bot_id in ((ALICE, BOT), (BOB, OTHER)):
        await bots.create(
            ctx, BotDraft(bot_id, "helper", "Helper", "#4f46e5", sample_template()), NOW
        )
    owner = ALICE.user_id
    scope = f"user:{owner}"
    try:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                """INSERT INTO public.blobs(owner_kind,owner_id,sha256,size,media_type,storage_key,refcount,created_at)
                 VALUES ('user',%s,%s,1,'text/plain','synthetic',2,%s)""",
                (owner, "a" * 64, NOW),
            )
            for index, file in enumerate((FILE, FILE2)):
                version = uid(850 + index)
                conn.execute(
                    """INSERT INTO public.library_items(owner_kind,owner_id,id,scope_id,name,kind,current_version_id,
                              tags,trust,provenance,version,created_at,updated_at)
                     VALUES ('user',%s,%s,%s,%s,'file',%s,'{}','internal','{}',1,%s,%s)""",
                    (owner, file, scope, f"file-{index}", version, NOW, NOW),
                )
                conn.execute(
                    """INSERT INTO public.file_versions(owner_kind,owner_id,item_id,id,blob_sha256,author,message,created_at)
                     VALUES ('user',%s,%s,%s,%s,'{}','synthetic',%s)""",
                    (owner, file, version, "a" * 64, NOW),
                )
            conn.execute(
                """INSERT INTO public.library_items(owner_kind,owner_id,id,scope_id,name,kind,
                          tags,trust,provenance,version,created_at,updated_at)
                 VALUES ('user',%s,%s,%s,'Folder','folder','{}','internal','{}',1,%s,%s)""",
                (owner, FOLDER, scope, NOW, NOW),
            )
        yield World(store, group_db)
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for stmt in (
                "DELETE FROM public.bots WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.skills WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.library_items WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.blobs WHERE owner_id=ANY(%s::uuid[])",
            ):
                conn.execute(stmt, ([owner, BOB.user_id],))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def skills_world(request: pytest.FixtureRequest) -> World:
    if request.param == "postgres":
        world = request.getfixturevalue("pg_skills")
        assert isinstance(world, World)
        return world
    fake = InMemorySkillStore(CATALOG)
    fake.files.update(((ALICE.user_id, FILE), (ALICE.user_id, FILE2)))
    fake.bots.update(((ALICE.user_id, BOT), (BOB.user_id, OTHER)))
    return World(fake, InMemoryEventLog(FakeClock(NOW)))


async def test_private_files_skills_and_bot_bindings_are_tenant_isolated(
    skills_world: World,
) -> None:
    store = skills_world.skills
    skill = await store.save(ALICE, DRAFT, NOW)
    await store.set_bindings(ALICE, BOT, (REF,), NOW)
    assert await store.skills(BOB) == []
    with pytest.raises(SkillNotFound):
        await store.save(BOB, DRAFT, NOW)
    with pytest.raises(SkillNotFound):
        await store.save(BOB, replace(skill, files=()), LATER, expected=1)
    with pytest.raises(SkillNotFound):
        await store.get(BOB, PERSONAL)
    with pytest.raises(SkillNotFound):
        await store.delete(BOB, PERSONAL, 1)
    with pytest.raises(SkillNotFound):
        await store.bindings(BOB, BOT)
    with pytest.raises(SkillNotFound):
        await store.resolved(BOB, BOT)
    with pytest.raises(SkillNotFound):
        await store.set_bindings(BOB, BOT, (), LATER)
    with pytest.raises(SkillNotFound):
        await store.set_bindings(BOB, OTHER, (REF,), LATER)
    assert await store.bindings(BOB, OTHER) == ()
    assert await store.resolved(ALICE, BOT) == (ResolvedSkill(skill, True),)
    # Names are private per tenant, with no fallback to someone else's matching slug.
    theirs = await store.save(BOB, replace(DRAFT, id=uid(852), files=(), body="Other"), NOW)
    assert await store.skills(BOB) == [theirs]


async def test_cas_files_sort_order_and_source(skills_world: World) -> None:
    store = skills_world.skills
    assert await store.skills(ALICE) == []
    with pytest.raises(SkillNotFound):
        await store.save(ALICE, replace(DRAFT, files=(FILE, FOLDER)), NOW)
    current = await store.save(ALICE, DRAFT, NOW)
    assert current == replace(DRAFT, created_at=NOW, updated_at=NOW)
    assert await store.get(ALICE, PERSONAL) == current
    with pytest.raises(SkillConflict):
        await store.save(ALICE, replace(current, id=uid(853)), LATER)
    with pytest.raises(InvalidSkill):
        await store.save(ALICE, replace(current, source="imported"), LATER, expected=1)
    other = await store.save(
        ALICE, replace(DRAFT, id=uid(853), name="article", source="imported"), NOW
    )
    assert await store.skills(ALICE) == [other, current]
    with pytest.raises(SkillConflict):
        await store.save(ALICE, replace(current, name=other.name), LATER, expected=1)
    changed = await store.save(
        ALICE, replace(current, name="review", files=(FILE,)), LATER, expected=1
    )
    assert changed == replace(current, name="review", files=(FILE,), version=2, updated_at=LATER)
    with pytest.raises(SkillConflict):
        await store.save(ALICE, current, LATER, expected=1)
    with pytest.raises(SkillConflict):
        await store.delete(ALICE, PERSONAL, 1)
    assert await store.get(ALICE, PERSONAL) == changed
    await store.delete(ALICE, PERSONAL, 2)
    assert await store.skills(ALICE) == [other]


async def test_trusted_namespace_and_binding_limits(skills_world: World) -> None:
    store = skills_world.skills
    for malformed in (
        BUILTIN,
        replace(DRAFT, name="mantle-spoof"),
        replace(DRAFT, name="x-" * 24),
        replace(DRAFT, name="has space"),
        replace(DRAFT, description="x" * 301),
        replace(DRAFT, body="x" * 20001),
        replace(DRAFT, files=(FILE, FILE)),
        replace(DRAFT, files=tuple(uid(i) for i in range(17))),
    ):
        with pytest.raises(InvalidSkill):
            await store.save(ALICE, malformed, NOW)
    await store.save(ALICE, DRAFT, NOW)
    await store.set_bindings(ALICE, BOT, (REF,), NOW)
    for malformed_bindings in (
        (SkillBinding(),),
        (SkillBinding(PERSONAL, BUILTIN.name),),
        (REF, replace(REF, pinned=False)),
        (BUILTIN_REF, BUILTIN_REF),
        tuple(SkillBinding(uid(i), pinned=True) for i in range(3)),
        tuple(SkillBinding(uid(i)) for i in range(17)),
    ):
        with pytest.raises(InvalidSkill):
            await store.set_bindings(ALICE, BOT, malformed_bindings, NOW)
    for unknown in (SkillBinding(builtin="mantle-unknown"), SkillBinding(uid(899))):
        with pytest.raises(SkillNotFound):
            await store.set_bindings(ALICE, BOT, (BUILTIN_REF, unknown), NOW)
    assert await store.bindings(ALICE, BOT) == (REF,)


async def test_grants_are_ordered_and_immutable_until_unbound(skills_world: World) -> None:
    store = skills_world.skills
    skill = await store.save(ALICE, DRAFT, NOW)
    bindings = (BUILTIN_REF, REF)
    assert await store.set_bindings(ALICE, BOT, bindings, NOW) == bindings
    assert await store.bindings(ALICE, BOT) == bindings
    assert await store.resolved(ALICE, BOT) == (
        ResolvedSkill(BUILTIN, False),
        ResolvedSkill(skill, True),
    )
    with pytest.raises(SkillConflict):
        await store.save(ALICE, replace(skill, name="changed"), LATER, expected=1)
    with pytest.raises(SkillConflict):
        await store.save(ALICE, replace(skill, body="changed"), LATER, expected=1)
    with pytest.raises(SkillConflict):
        await store.delete(ALICE, PERSONAL, 1)
    await store.set_bindings(ALICE, BOT, (BUILTIN_REF,), LATER)
    await store.delete(ALICE, PERSONAL, 1)
    assert await store.resolved(ALICE, BOT) == (ResolvedSkill(BUILTIN, False),)


async def test_grants_join_the_callers_transaction(skills_world: World) -> None:
    store = skills_world.skills
    current = await store.save(ALICE, DRAFT, NOW)
    await store.set_bindings(ALICE, BOT, (BUILTIN_REF,), NOW)
    with pytest.raises(RuntimeError, match="rollback"):
        async with skills_world.transactions.unit_of_work(ALICE) as work:
            with pytest.raises(InvalidUnitOfWork):
                await store.set_bindings(BOB, OTHER, (BUILTIN_REF,), NOW, work=work)
            assert await store.get(ALICE, PERSONAL, work=work) == current
            await store.set_bindings(ALICE, BOT, (REF,), LATER, work=work)
            assert await store.resolved(ALICE, BOT, work=work) == (ResolvedSkill(current, True),)
            raise RuntimeError("rollback")
    assert await store.bindings(ALICE, BOT) == (BUILTIN_REF,)
    with pytest.raises(InvalidUnitOfWork):
        await store.get(ALICE, PERSONAL, work=work)


async def test_trashed_file_disappears_and_unbinding_remains_possible(skills_world: World) -> None:
    store = skills_world.skills
    current = await store.save(ALICE, DRAFT, NOW)
    await store.set_bindings(ALICE, BOT, (REF,), NOW)
    if isinstance(store, InMemorySkillStore):
        store.files.remove((ALICE.user_id, FILE))
    else:
        db = skills_world.transactions
        assert isinstance(db, Database)
        async with db.unit_of_work(ALICE) as unit:
            await unit.connection_for(db, ALICE).execute(
                "UPDATE public.library_items SET deleted_at=$3,trash_root=$2 WHERE owner_id=$1 AND id=$2",
                ALICE.user_id,
                FILE,
                LATER,
            )
    assert await store.resolved(ALICE, BOT) == (
        ResolvedSkill(replace(current, files=(FILE2,)), True),
    )
    await store.set_bindings(ALICE, BOT, (), LATER)
    with pytest.raises(SkillNotFound):
        await store.save(ALICE, current, LATER, expected=1)
    assert await store.bindings(ALICE, BOT) == ()


@pytest.mark.integration
async def test_two_writers_cannot_both_replace_the_same_version(pg_skills: World) -> None:
    store = pg_skills.skills
    first = await store.save(ALICE, DRAFT, NOW)
    outcomes = await asyncio.gather(
        *(store.save(ALICE, replace(first, body=body), LATER, expected=1) for body in ("A", "B")),
        return_exceptions=True,
    )
    assert sum(isinstance(item, SkillConflict) for item in outcomes) == 1
    assert await store.get(ALICE, PERSONAL) in outcomes


@pytest.mark.integration
async def test_application_role_cannot_cross_tenant_foreign_keys(pg_skills: World) -> None:
    db = pg_skills.transactions
    assert isinstance(db, Database)
    store = pg_skills.skills
    await store.save(ALICE, DRAFT, NOW)
    await store.set_bindings(ALICE, BOT, (REF,), NOW)
    other_id = uid(866)
    await store.save(BOB, replace(DRAFT, id=other_id, files=()), NOW)
    async with db.unit_of_work(BOB) as unit:
        conn = unit.connection_for(db, BOB)
        for query in (
            "SELECT 1 FROM public.skills WHERE owner_id=$1",
            "SELECT 1 FROM public.skill_files WHERE owner_id=$1",
            "SELECT 1 FROM public.bot_skills WHERE owner_id=$1",
        ):
            assert not await conn.fetch(query, ALICE.user_id)
    for bot, skill in ((OTHER, PERSONAL), (BOT, other_id)):
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with db.unit_of_work(BOB) as unit:
                await unit.connection_for(db, BOB).execute(
                    """INSERT INTO public.bot_skills(owner_kind,owner_id,bot_id,position,skill_id,created_at)
                       VALUES('user',$1,$2,0,$3,$4)""",
                    BOB.user_id,
                    bot,
                    skill,
                    NOW,
                )
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        async with db.unit_of_work(BOB) as unit:
            await unit.connection_for(db, BOB).execute(
                """INSERT INTO public.skill_files(owner_kind,owner_id,skill_id,position,item_id)
                   VALUES('user',$1,$2,0,$3)""",
                BOB.user_id,
                other_id,
                FILE,
            )
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with db.unit_of_work(BOB) as unit:
            await unit.connection_for(db, BOB).execute(
                """INSERT INTO public.bot_skills(owner_kind,owner_id,bot_id,position,builtin,created_at)
                   VALUES('user',$1,$2,1,$3,$4)""",
                ALICE.user_id,
                BOT,
                BUILTIN.name,
                NOW,
            )


@pytest.mark.integration
async def test_grant_and_delete_are_serialized(pg_skills: World) -> None:
    store = pg_skills.skills
    current = await store.save(ALICE, DRAFT, NOW)
    grant, removal = await asyncio.gather(
        store.set_bindings(ALICE, BOT, (REF,), LATER),
        store.delete(ALICE, PERSONAL, 1),
        return_exceptions=True,
    )
    if grant == (REF,):
        assert isinstance(removal, SkillConflict)
        assert await store.resolved(ALICE, BOT) == (ResolvedSkill(current, True),)
    else:
        assert isinstance(grant, SkillNotFound)
        assert removal is None
        assert await store.bindings(ALICE, BOT) == ()
        assert await store.skills(ALICE) == []
