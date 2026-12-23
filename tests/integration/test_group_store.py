"""Run the group contract against the fake and PostgreSQL stores."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import EventLog
from mantle.substrate.groups import PostgresGroupStore
from mantle.substrate.groups_fakes import InMemoryGroupStore
from mantle.substrate.groups_protocol import (
    WRITE_ROLES,
    GroupNotFound,
    GroupStore,
    GroupUserNotFound,
    LastGroupOwner,
)

OWNER = UUID(int=1801)
EDITOR = UUID(int=1802)
VIEWER = UUID(int=1803)
STRANGER = UUID(int=1804)
USERS = {OWNER: "g18_owner", EDITOR: "g18_editor", VIEWER: "g18_viewer", STRANGER: "g18_stranger"}


@dataclass(slots=True)
class Groups:
    store: GroupStore
    events: EventLog
    clock: FakeClock

    async def context(self, user: UUID) -> TenantContext:
        memberships = await self.store.memberships(user)
        return TenantContext(
            user,
            tuple(m.group_id for m in memberships),
            tuple(m.group_id for m in memberships if m.role in WRITE_ROLES),
        )


@pytest.fixture
async def group_db(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        for user, name in USERS.items():
            conn.execute(
                """
                INSERT INTO auth.users (id, username, email, password_hash, status, created_at)
                VALUES (%s, %s, %s, 'fixture-only', 'active', CURRENT_TIMESTAMP)
                """,
                (user, name, f"{name}@example.test"),
            )
    db = await Database.open(migrated_database.app, min_size=1, max_size=4)
    try:
        yield db
    finally:
        await db.close()
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            users = list(USERS)
            groups = [
                row[0]
                for row in conn.execute(
                    "SELECT DISTINCT owner_id FROM public.group_members "
                    "WHERE user_id = ANY(%s::uuid[])",
                    (users,),
                ).fetchall()
            ]
            owners = users + groups
            conn.execute(
                "DELETE FROM public.memory_access_log WHERE owner_id = ANY(%s::uuid[])", (owners,)
            )
            conn.execute("DELETE FROM public.refs WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM public.records WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute(
                "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[]) "
                "AND parent_id IS NOT NULL",
                (owners,),
            )
            conn.execute("DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM public.groups WHERE id = ANY(%s::uuid[])", (groups,))
            conn.execute("DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM auth.users WHERE id = ANY(%s::uuid[])", (users,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def groups(request: pytest.FixtureRequest) -> Groups:
    clock = FakeClock(SystemClock().now())
    if request.param == "postgres":
        db = request.getfixturevalue("group_db")
        events = PostgresEventLog(db, clock)
        return Groups(PostgresGroupStore(db, events), events, clock)
    memory = InMemoryEventLog(clock)
    return Groups(InMemoryGroupStore(memory, USERS), memory, clock)


async def _team(groups: Groups, number: int) -> UUID:
    owner = await groups.context(OWNER)
    created = await groups.store.create(owner, UUID(int=number), "Vision lab", groups.clock.now())
    assert created.role == "owner" and created.created_by == OWNER
    owner = await groups.context(OWNER)
    now = groups.clock.now()
    added = await groups.store.set_member(owner, created.id, "G18_Editor", "editor", now)
    assert added.user_id == EDITOR and added.changed
    await groups.store.set_member(owner, created.id, "g18_viewer", "viewer", now)
    return created.id


async def test_memberships_shape_the_principal_and_visibility(groups: Groups) -> None:
    team = await _team(groups, 1810)
    owner, editor, viewer, stranger = [
        await groups.context(user) for user in (OWNER, EDITOR, VIEWER, STRANGER)
    ]
    assert owner.group_write_ids == (team,) and editor.group_write_ids == (team,)
    assert viewer.group_ids == (team,) and viewer.group_write_ids == ()
    assert stranger.group_ids == ()
    assert [g.role for g in await groups.store.list_groups(viewer)] == ["viewer"]
    assert await groups.store.get(stranger, team) is None
    assert await groups.store.list_groups(stranger) == []
    with pytest.raises(GroupNotFound):
        await groups.store.list_members(stranger, team)
    # A context that predates the membership does not see the group yet.
    assert await groups.store.get(TenantContext(VIEWER), team) is None
    members = await groups.store.list_members(viewer, team)
    assert [(m.username, m.role) for m in members] == [
        ("g18_owner", "owner"),
        ("g18_editor", "editor"),
        ("g18_viewer", "viewer"),
    ]
    events = await groups.events.list(owner, types={"group.created", "group.member_added"})
    assert [event.type for event in events] == [
        "group.created",
        "group.member_added",
        "group.member_added",
    ]
    assert events[1].payload["member_id"] == str(EDITOR) and events[1].payload["role"] == "editor"


async def test_only_owners_change_members_and_names(groups: Groups) -> None:
    team = await _team(groups, 1811)
    editor = await groups.context(EDITOR)
    viewer = await groups.context(VIEWER)
    now = groups.clock.now()
    with pytest.raises(GroupNotFound):
        await groups.store.set_member(editor, team, "g18_editor", "owner", now)
    with pytest.raises(GroupNotFound):
        await groups.store.set_member(editor, team, "g18_stranger", "viewer", now)
    with pytest.raises(GroupNotFound):
        await groups.store.rename(editor, team, "Taken over", now)
    with pytest.raises(GroupNotFound):
        await groups.store.remove_member(editor, team, VIEWER, now)
    # Anyone may leave.
    left = await groups.store.remove_member(viewer, team, VIEWER, now)
    assert left.role == "viewer" and left.changed
    assert await groups.store.memberships(VIEWER) == ()

    owner = await groups.context(OWNER)
    groups.clock.advance(timedelta(minutes=1))
    renamed = await groups.store.rename(owner, team, "Vision group", groups.clock.now())
    assert renamed.name == "Vision group" and renamed.updated_at == groups.clock.now()
    assert (await groups.store.get(owner, team)) == renamed
    with pytest.raises(GroupUserNotFound):
        await groups.store.set_member(owner, team, "g18_nobody", "viewer", now)
    unchanged = await groups.store.set_member(owner, team, "g18_editor", "editor", now)
    assert not unchanged.changed


async def test_a_group_always_keeps_an_owner(groups: Groups) -> None:
    team = await _team(groups, 1812)
    owner = await groups.context(OWNER)
    now = groups.clock.now()
    with pytest.raises(LastGroupOwner):
        await groups.store.set_member(owner, team, "g18_owner", "editor", now)
    with pytest.raises(LastGroupOwner):
        await groups.store.remove_member(owner, team, OWNER, now)
    await groups.store.set_member(owner, team, "g18_editor", "owner", now)
    demoted = await groups.store.set_member(owner, team, "g18_owner", "viewer", now)
    assert demoted.role == "viewer"
    assert [m.role for m in await groups.store.memberships(OWNER)] == ["viewer"]


@pytest.mark.integration
async def test_concurrent_owner_exits_leave_one_owner(group_db: Database) -> None:
    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(group_db, clock)
    groups = Groups(PostgresGroupStore(group_db, events), events, clock)
    team = await _team(groups, 1813)
    owner = await groups.context(OWNER)
    await groups.store.set_member(owner, team, "g18_editor", "owner", clock.now())
    contexts = [await groups.context(user) for user in (OWNER, EDITOR)]
    results = await asyncio.gather(
        *(groups.store.remove_member(ctx, team, ctx.user_id, clock.now()) for ctx in contexts),
        return_exceptions=True,
    )
    assert sum(isinstance(result, LastGroupOwner) for result in results) == 1
    remaining = await groups.store.memberships(OWNER) + await groups.store.memberships(EDITOR)
    assert [m.role for m in remaining] == ["owner"]


@pytest.mark.integration
async def test_application_cannot_write_groups_directly(group_db: Database) -> None:
    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(group_db, clock)
    groups = Groups(PostgresGroupStore(group_db, events), events, clock)
    team = await _team(groups, 1814)
    editor = await groups.context(EDITOR)
    async with group_db.tenant_transaction(editor) as conn:
        with pytest.raises(Exception, match="permission denied"):
            await conn.execute(
                "UPDATE public.group_members SET role = 'owner' WHERE owner_id = $1", team
            )
    async with group_db.tenant_transaction(TenantContext(STRANGER)) as conn:
        assert await conn.fetchval("SELECT count(*) FROM public.groups WHERE id = $1", team) == 0
        # The membership function only lists members to a member.
        assert await conn.fetch("SELECT * FROM public.mantle_group_members($1)", team) == []
        # A forged caller id cannot act for the owner.
        outcome = await conn.fetchval(
            "SELECT outcome FROM public.mantle_set_group_member($1, $2, $3, $4)",
            team,
            "g18_stranger",
            "owner",
            clock.now(),
        )
        assert outcome == "not_found"
    async with group_db.tenant_transaction(TenantContext(OWNER)) as conn:
        scope = await conn.fetchval(
            "SELECT count(*) FROM public.scopes WHERE id = $1", f"group:{team}"
        )
        assert scope == 0  # The scope is only visible with the group in the context.
    owner = await groups.context(OWNER)
    async with group_db.tenant_transaction(owner) as conn:
        assert (
            await conn.fetchval("SELECT kind FROM public.scopes WHERE id = $1", f"group:{team}")
            == "group"
        )
