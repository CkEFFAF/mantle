"""L-13. Projection, withdrawal and owner-only morning digest."""

import asyncio
from dataclasses import replace
from datetime import timedelta

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from conftest import ROOT, DatabaseUrls, psycopg_url
from isolated_postgres import isolated_database
from test_group_store import group_db as group_db
from test_learning_store import ME, NOW, THEM, uid
from test_learning_store import learning_db as learning_db

from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.learning.sources import Sources
from mantle.substrate.channels import PostgresChannelStore
from mantle.substrate.channels_fakes import InMemoryChannelStore
from mantle.substrate.channels_protocol import Schedule, Summary
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_practice import PostgresPracticeStore
from mantle.substrate.learning_protocol import Link, Membership, Node, Source, Space
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_protocol import MemoryChanges, MemoryForbidden, Readers
from mantle.substrate.scopes import PostgresScopeStore

HUB = f"user:{ME.user_id}/domain:learning/project:hub"


@pytest.fixture
async def hub(learning_db: Database, migrated_database: DatabaseUrls):
    clock = FakeClock(NOW)
    ids = UUID7Source(clock)
    events = PostgresEventLog(learning_db, clock)
    scopes = PostgresScopeStore(learning_db, events, ids)
    try:
        d = await scopes.create(ME, f"user:{ME.user_id}", "domain", "learning", "学习", NOW)
        await scopes.create(ME, d.id, "project", "hub", "学习群聊", NOW)
        yield (
            PostgresLearningStore(learning_db, ids, clock),
            PostgresMemoryStore(learning_db, events, ids=ids),
        )
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("DELETE FROM public.memory_lineage WHERE owner_id=%s", (ME.user_id,))
            conn.execute(
                "DELETE FROM public.memory_items WHERE owner_id=%s AND kind='knowledge'",
                (ME.user_id,),
            )
            conn.execute("DELETE FROM public.events WHERE owner_id=%s", (ME.user_id,))


async def _example(store):
    space = await store.save_space(ME, Space(uid(201), "Math"), NOW)
    target = await store.save_node(ME, Node(uid(202), "Matrix", gist="Rows of numbers"), NOW)
    other = await store.save_node(ME, Node(uid(203), "Vector", known_state="confirmed"), NOW)
    await store.set_membership(ME, Membership(space.id, target.id, state="joined"), NOW)
    await store.set_membership(ME, Membership(space.id, other.id), NOW)
    return space, target, other


@pytest.mark.integration
async def test_joined_projection_is_atomic_idempotent_and_scoped(hub):
    store, memory = hub
    space, target, other = await _example(store)
    link = await store.save_link(
        ME, Link(uid(204), other.id, target.id, "pre", note="Private", verified=False), NOW
    )
    assert not await memory.list_items(ME, HUB)
    verified = await store.save_link(ME, replace(link, verified=True), NOW, expected=link.version)
    [first] = await memory.list_items(ME, HUB)
    assert first.kind == "knowledge" and first.trust == "untrusted" and first.tier == "tentative"
    assert first.provenance["source"] == f"learn.node:{target.id}"
    assert "Matrix" in first.content and "Rows of numbers" in first.content
    assert "Private" not in first.content and "Vector" not in first.content
    assert f"{other.id} → pre" in first.content
    assert await memory.get(THEM, first.id) is None
    with pytest.raises(MemoryForbidden):
        await memory.update(ME, first.id, MemoryChanges(content="tampered"), first.version, NOW)
    await store.save_link(ME, replace(verified, note="new secret"), NOW, expected=verified.version)
    [after] = await memory.list_items(ME, HUB)
    assert after == first
    await store.save_node(ME, replace(target, gist="bank account"), NOW, expected=target.version)
    [flagged] = await memory.list_items(ME, HUB)
    assert flagged.id == first.id and flagged.sensitivity == "sensitive"
    await memory.update(ME, first.id, MemoryChanges(readers=Readers("none")), flagged.version, NOW)
    await store.remove_membership(ME, space.id, other.id)
    assert not await memory.list_items(ME, HUB)
    [expired] = await memory.list_items(ME, HUB, status="expired")
    assert expired.content == "[withdrawn]"
    await store.set_membership(ME, Membership(space.id, other.id), NOW)
    [rejoined] = await memory.list_items(ME, HUB)
    assert rejoined.id == first.id and rejoined.readers == Readers("none")
    await memory.retract(ME, rejoined.id, NOW)
    await store.remove_membership(ME, space.id, other.id)
    await store.set_membership(ME, Membership(space.id, other.id), NOW)
    assert not await memory.list_items(ME, HUB)


@pytest.mark.integration
async def test_link_moves_last_space_deletion_and_node_deletion(hub):
    store, memory = hub
    space, target, other = await _example(store)
    second = await store.save_space(ME, Space(uid(205), "Physics"), NOW)
    for node in (target, other):
        await store.set_membership(ME, Membership(second.id, node.id, state="joined"), NOW)
    link = await store.save_link(ME, Link(uid(206), other.id, target.id, "pre"), NOW)
    assert len(await memory.list_items(ME, HUB)) == 2
    await store.delete_space(ME, second.id)
    assert len(await memory.list_items(ME, HUB)) == 1
    peer = await store.save_node(ME, Node(uid(207), "Tensor"), NOW)
    await store.set_membership(ME, Membership(space.id, peer.id, state="joined"), NOW)
    await store.save_link(ME, replace(link, dst=peer.id), NOW, expected=link.version)
    [moved] = await memory.list_items(ME, HUB)
    assert "Tensor" in moved.content
    await store.delete_node(ME, other.id)
    assert not await memory.list_items(ME, HUB)
    await store.save_link(ME, Link(uid(208), target.id, peer.id, "ana"), NOW)
    assert len(await memory.list_items(ME, HUB)) == 2
    await store.delete_space(ME, space.id)
    assert not await memory.list_items(ME, HUB)


@pytest.mark.integration
async def test_concurrent_links_capped_at_five_and_source_withdrawal(hub):
    store, memory = hub
    space, target, other = await _example(store)
    source = await store.add_source(
        ME, Source(uid(210), "Import", "paste", "private quote", "d" * 64, space.id), NOW
    )
    links = await asyncio.gather(
        *(
            store.save_link(
                ME, Link(uid(211 + i), target.id, other.id, kind, origin="material"), NOW
            )
            for i, kind in enumerate(("pre", "cause", "part", "ana", "con", "ex"))
        )
    )
    [item] = await memory.list_items(ME, HUB)
    assert item.content.count("→") == 5 and "ex →" not in item.content
    await store.record_additions(ME, source.id, (), tuple(link.id for link in links), NOW)
    # Verified user connections survive removal of a material. Only a lost
    # connection or membership withdraws its derived knowledge.
    assert await Sources(store, UUID7Source(), FakeClock(NOW).now).remove(ME, source.id) == (0, 0)
    assert (await memory.list_items(ME, HUB)) == [item]
    await asyncio.gather(*(store.delete_link(ME, link.id) for link in links))
    assert not await memory.list_items(ME, HUB)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def digest_repo(request):
    if request.param == "fake":
        yield InMemoryChannelStore(), None, None
        return
    db = request.getfixturevalue("learning_db")
    urls = request.getfixturevalue("migrated_database")
    try:
        yield PostgresChannelStore(db, PostgresEventLog(db, FakeClock(NOW))), db, urls
    finally:
        with psycopg.connect(psycopg_url(urls.admin)) as conn:
            owners = ([ME.user_id, THEM.user_id],)
            for statement in (
                "DELETE FROM public.notifications WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.notification_settings WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.events WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM admin.jobs WHERE owner_id=ANY(%s::uuid[]) AND kind='notification.morning'",
            ):
                conn.execute(statement, owners)


async def test_due_learning_summary_counts_only_this_owner_once(digest_repo):
    repo, db, urls = digest_repo
    morning = NOW.replace(hour=8)
    settings = Schedule(zone="UTC", hour=8, away_hours=2)
    for i, ctx in enumerate((ME, THEM)):
        await repo.activity(ctx, NOW, uid(230 + i), settings=settings)
    for n, offset in ((1, -1), (2, 0), (3, 1)):
        key = uid(240 + n)
        due = morning + timedelta(minutes=offset)
        if db:
            await PostgresLearningStore(db).save_node(ME, Node(key, f"secret {n}"), NOW)
            await PostgresPracticeStore(db).enqueue(ME, key, due)
        else:
            repo.review_dates[ME.user_id, key] = due
    answers = await asyncio.gather(*(repo.activity(ME, morning, uid(250 + i)) for i in range(2)))
    assert [v.learning_due for v in answers if v] == [2]
    assert await repo.activity(THEM, morning, uid(253)) is None
    assert await repo.activity(ME, morning + timedelta(hours=3), uid(254)) is None
    if db:
        with psycopg.connect(psycopg_url(urls.admin)) as conn:
            [row] = conn.execute(
                "SELECT title,body FROM public.notifications WHERE owner_id=%s AND kind='digest.ready'",
                (ME.user_id,),
            ).fetchall()
            assert (
                "2" in row[0]
                and "secret" not in row[1]
                and Summary.model_validate_json(row[1]).learning_due == 2
            )
            [event] = conn.execute(
                "SELECT payload FROM public.events WHERE owner_id=%s AND type='learning.review.due'",
                (ME.user_id,),
            ).fetchall()
            assert event[0] == {"user_id": str(ME.user_id), "count": 2}


@pytest.mark.integration
def test_0086_projects_old_graph_per_owner_and_can_upgrade_twice(
    database_urls: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    with isolated_database(database_urls) as db:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", db.owner)
        command.upgrade(config, "0085")
        acl = """
            SELECT
              has_column_privilege('mantle_maintenance','public.memory_items','content','SELECT'),
              has_column_privilege('mantle_maintenance','public.memory_items','status','SELECT'),
              has_column_privilege('mantle_maintenance','public.memory_read_grants','memory_id','SELECT'),
              has_table_privilege('mantle_maintenance','public.memory_read_grants','DELETE'),
              has_table_privilege('mantle_maintenance','public.memory_search_terms','DELETE'),
              has_column_privilege('mantle_maintenance','public.memory_search_terms','term','SELECT')
        """
        with psycopg.connect(db.admin) as conn:
            conn.execute("""REVOKE ALL ON public.memory_items,public.memory_read_grants,
                public.memory_search_terms,public.learn_nodes,public.learn_memberships,
                public.learn_links,public.scopes FROM mantle_maintenance""")
            conn.execute("GRANT SELECT(status) ON public.memory_items TO mantle_maintenance")
            conn.execute(
                "GRANT DELETE,SELECT(term) ON public.memory_search_terms TO mantle_maintenance"
            )
            prior = conn.execute(acl).fetchone()
            assert prior == (False, True, False, False, True, True)
            for owner in (ME.user_id, THEM.user_id):
                scope = f"user:{owner}"
                for kind, suffix in (
                    ("user", ""),
                    ("domain", "/domain:learning"),
                    ("project", "/project:hub"),
                ):
                    conn.execute(
                        "INSERT INTO public.scopes(id,owner_kind,owner_id,kind,parent_id) VALUES(%s,'user',%s,%s,%s)",
                        (scope + suffix, owner, kind, scope if suffix else None),
                    )
                    scope += suffix
                conn.execute(
                    """INSERT INTO public.learn_spaces(owner_id,owner_kind,id,title,kind,created_at,updated_at)
                       VALUES (%s,'user',%s,'Math','research',%s,%s)""",
                    (owner, uid(100), NOW, NOW),
                )
                for n, label in (
                    (101, "salary" if owner == ME.user_id else "Matrix"),
                    (102, "Vector"),
                ):
                    conn.execute(
                        """INSERT INTO public.learn_nodes(owner_id,owner_kind,id,label,known_state,created_at,updated_at)
                           VALUES (%s,'user',%s,%s,'confirmed',%s,%s)""",
                        (owner, uid(n), label, NOW, NOW),
                    )
                    conn.execute(
                        """INSERT INTO public.learn_memberships(owner_id,owner_kind,space_id,node_id,role,state)
                           VALUES (%s,'user',%s,%s,'detail',%s)""",
                        (owner, uid(100), uid(n), "joined" if n == 101 else "todo"),
                    )
                conn.execute(
                    """INSERT INTO public.learn_links(owner_id,owner_kind,id,src,dst,type,origin,status,created_at,updated_at)
                       VALUES (%s,'user',%s,%s,%s,'pre','user','accepted',%s,%s)""",
                    (owner, uid(104), uid(101), uid(102), NOW, NOW),
                )
        command.upgrade(config, "0086")
        query = "SELECT owner_id,id,sensitivity,status,content FROM public.memory_items WHERE kind='knowledge' ORDER BY owner_id"
        with psycopg.connect(db.admin) as conn:
            assert conn.execute(acl).fetchone() == prior
            before = conn.execute(query).fetchall()
            assert len(before) == 2 and before[0][1] != before[1][1]
            assert {r[0]: r[2] for r in before} == {ME.user_id: "sensitive", THEM.user_id: "normal"}
            assert conn.execute(
                "SELECT has_column_privilege('mantle_maintenance','public.memory_items','content','SELECT')"
            ).fetchone() == (False,)
        command.downgrade(config, "0085")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute(acl).fetchone() == prior
            assert [r[3:] for r in conn.execute(query)] == [("expired", "[withdrawn]")] * 2
        command.upgrade(config, "0086")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute(acl).fetchone() == prior
            assert conn.execute(query).fetchall() == before
