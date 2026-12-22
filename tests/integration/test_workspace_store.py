"""Workspace contract: versioned defaults, member replacement, activity and tenant isolation."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from conftest import ROOT, DatabaseUrls, psycopg_url
from isolated_postgres import isolated_database
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.protocol import InvalidUnitOfWork
from mantle.substrate.scopes_fakes import InMemoryScopeStore
from mantle.substrate.usage import PostgresUsageStore
from mantle.substrate.usage_protocol import UsageEntry
from mantle.substrate.workspaces import PostgresWorkspaceStore
from mantle.substrate.workspaces_fakes import FakeWorkspaceStore
from mantle.substrate.workspaces_protocol import (
    InvalidSetting,
    LimitExceeded,
    NotFound,
    VersionConflict,
    Workspace,
    WorkspaceBot,
    WorkspaceStore,
)


def uid(i: int) -> UUID:
    return UUID(int=0x01900000_0000_7000_8000_000000000000 + 83000 + i)


ME, THEM = TenantContext(OWNER), TenantContext(STRANGER)
NOW = datetime(2026, 12, 21, tzinfo=UTC)
ONE, TWO, THREE, OTHER = uid(1), uid(2), uid(3), uid(4)
BOTS = {(OWNER, ONE), (OWNER, TWO), (OWNER, THREE), (STRANGER, OTHER)}
BUILTIN_KEYS = ("research", "learning", "daily")


def defaults(user: UUID = OWNER) -> tuple[Workspace, ...]:
    return tuple(
        Workspace(
            uid(10 + i),
            key,
            f"user:{user}/domain:{key}",
            key,
            key,
            i,
            False,
            {},
            1,
            (WorkspaceBot(ONE if user == OWNER else OTHER, True),) if i == 0 else (),
        )
        for i, key in enumerate(BUILTIN_KEYS)
    )


def custom(i: int) -> Workspace:
    return Workspace(
        uid(20 + i), f"c-{i}", f"user:{OWNER}/domain:c-{i}", str(i), "folder", i + 3, False, {}, 1
    )


AGENT_SCOPES = {(u, b): f"user:{u}/agent:bot-{b.hex[-6:]}" for u, b in BOTS}
SCOPES = {(u, w.scope_id) for u in (OWNER, STRANGER) for w in defaults(u)}
SCOPES.update((OWNER, custom(i).scope_id) for i in range(9))


@pytest.fixture
async def workspace_db(
    group_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    url = psycopg_url(migrated_database.admin)
    try:
        with psycopg.connect(url) as conn:
            for user in (OWNER, STRANGER):
                conn.execute(
                    "INSERT INTO public.scopes(id,owner_kind,owner_id,kind) VALUES(%s,'user',%s,'user')",
                    (f"user:{user}", user),
                )
            for user, scope in SCOPES:
                conn.execute(
                    """INSERT INTO public.scopes(id,owner_kind,owner_id,kind,parent_id)
                    VALUES (%s,'user',%s,'domain',%s)""",
                    (scope, user, f"user:{user}"),
                )
            for user, bot in BOTS:
                conn.execute(
                    """INSERT INTO public.scopes(id,owner_kind,owner_id,kind,parent_id)
                       VALUES (%s,'user',%s,'agent',%s)""",
                    (AGENT_SCOPES[user, bot], user, f"user:{user}"),
                )
                conn.execute(
                    """INSERT INTO public.bots(
                       id,owner_kind,owner_id,slug,name,avatar_color,role,scope_id,
                       permission_mode,created_at,updated_at)
                       VALUES (%s,'user',%s,%s,'Test','#123456','assistant@1',%s,'{}',%s,%s)""",
                    (bot, user, "bot-" + bot.hex[-6:], AGENT_SCOPES[user, bot], NOW, NOW),
                )
        yield group_db
    finally:
        with psycopg.connect(url) as conn:
            users = ([OWNER, STRANGER],)
            conn.execute("DELETE FROM public.usage_records WHERE owner_id=ANY(%s::uuid[])", users)
            conn.execute("DELETE FROM public.usage_hourly WHERE owner_id=ANY(%s::uuid[])", users)
            conn.execute("DELETE FROM public.tasks WHERE owner_id=ANY(%s::uuid[])", users)
            conn.execute("DELETE FROM public.triggers WHERE owner_id=ANY(%s::uuid[])", users)
            conn.execute("DELETE FROM public.bots WHERE owner_id=ANY(%s::uuid[])", users)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> WorkspaceStore:
    if request.param == "postgres":
        return PostgresWorkspaceStore(request.getfixturevalue("workspace_db"))
    result = FakeWorkspaceStore(BOTS.copy(), scopes=SCOPES.copy())
    result.agent_scopes.update(AGENT_SCOPES)
    return result


async def test_workspace_backfill_is_atomic_idempotent_and_cannot_resurrect(
    store: WorkspaceStore,
) -> None:
    research, learn, daily = defaults()
    assert await store.keys_for_bot(ME, ONE) is None
    with pytest.raises(NotFound):
        await store.ensure(ME, (research, learn, replace(daily, bots=(WorkspaceBot(OTHER),))), NOW)
    assert await store.list_workspaces(ME) == []
    with pytest.raises(InvalidSetting):
        await store.ensure(ME, (research, learn), NOW)
    with pytest.raises(InvalidSetting):
        await store.ensure(ME, (research, learn, replace(daily, bots=research.bots)), NOW)
    await asyncio.gather(*(store.ensure(ME, defaults(), NOW) for _ in range(2)))
    assert await store.list_workspaces(ME) == list(defaults())
    assert await store.keys_for_bot(ME, ONE) == ("research",)
    assert await store.keys_for_bot(ME, TWO) == ()
    await store.add_new_bots(ME, "research", (TWO, ONE, TWO, THREE), NOW)
    await store.add_new_bots(ME, "daily", (TWO,), NOW)
    rows = await store.list_workspaces(ME)
    assert rows[0].bots == (
        WorkspaceBot(ONE, True),
        WorkspaceBot(TWO, True, 1),
        WorkspaceBot(THREE, True, 2),
    )
    assert [w.version for w in rows] == [2, 1, 1]
    removed = await store.replace_bots(ME, research.id, 2, (), NOW)
    await store.ensure(ME, defaults(), NOW)
    assert await store.keys_for_bot(ME, ONE) == ()
    assert await store.list_workspaces(ME) == [removed, learn, daily]


async def test_workspace_metadata_is_versioned_and_independent_of_members(
    store: WorkspaceStore,
) -> None:
    await store.ensure(ME, defaults(), NOW)
    research, learn, daily = defaults()
    changed = replace(
        research,
        title="Project",
        hidden=True,
        idx=3,
        icon="star",
        settings={"automation.paused": True},
        bots=(),
    )
    saved = await store.update(ME, changed, NOW)
    assert saved == replace(changed, version=2, bots=research.bots)
    assert await store.keys_for_bot(ME, ONE) == ("research",)
    saved.settings.clear()
    changed.settings.clear()
    rows = await store.list_workspaces(ME)
    assert rows[:2] == [learn, daily]
    assert rows[2].settings == {"automation.paused": True}
    with pytest.raises(VersionConflict):
        await store.update(ME, research, NOW)
    with pytest.raises(VersionConflict):
        await store.replace_bots(ME, research.id, 1, (), NOW)
    with pytest.raises(InvalidSetting):
        await store.update(ME, replace(saved, key=daily.key, scope_id=daily.scope_id), NOW)
    for row in rows:
        with pytest.raises(InvalidSetting):
            await store.delete(ME, row.id, row.version)


async def test_primary_switch_and_rejection_roll_back_all_affected_versions(
    store: WorkspaceStore,
) -> None:
    await store.ensure(ME, defaults(), NOW)
    research, learn, daily = defaults()
    target = (WorkspaceBot(TWO, True), WorkspaceBot(ONE, True, idx=99, pending=5))
    current = await store.replace_bots(ME, learn.id, 1, target, NOW + timedelta(minutes=1))
    assert current.bots == (WorkspaceBot(TWO, True), WorkspaceBot(ONE, True, 1))
    assert await store.keys_for_bot(ME, ONE) == ("learning", "research")
    first = replace(research, bots=(WorkspaceBot(ONE),), version=2)
    assert await store.list_workspaces(ME) == [first, current, daily]
    with pytest.raises(VersionConflict):
        await store.update(ME, research, NOW)
    with pytest.raises(InvalidSetting):
        await store.replace_bots(ME, learn.id, 2, (WorkspaceBot(TWO), WorkspaceBot(TWO)), NOW)
    with pytest.raises(NotFound):
        await store.replace_bots(
            ME, research.id, 2, (WorkspaceBot(TWO, True), WorkspaceBot(OTHER)), NOW
        )
    assert await store.list_workspaces(ME) == [first, current, daily]
    assert await store.keys_for_bot(ME, TWO) == ("learning",)


async def test_workspace_contract_rejects_foreign_data(store: WorkspaceStore) -> None:
    await store.ensure(ME, defaults(), NOW)
    research = defaults()[0]
    assert await store.list_workspaces(THEM) == []
    assert await store.keys_for_bot(THEM, ONE) is None
    with pytest.raises(NotFound):
        await store.ensure(THEM, defaults(), NOW)
    with pytest.raises(NotFound):
        await store.create(THEM, custom(0), NOW)
    with pytest.raises(NotFound):
        await store.update(THEM, research, NOW)
    with pytest.raises(NotFound):
        await store.delete(THEM, research.id, 1)
    with pytest.raises(NotFound):
        await store.replace_bots(THEM, research.id, 1, (WorkspaceBot(OTHER),), NOW)
    with pytest.raises(NotFound):
        await store.add_new_bots(THEM, "research", (ONE,), NOW)
    await store.ensure(THEM, defaults(STRANGER), NOW)
    # Workspace UUIDs deliberately collide across accounts.
    assert await store.keys_for_bot(THEM, ONE) == ()
    assert await store.keys_for_bot(ME, OTHER) == ()
    with pytest.raises(NotFound):
        await store.add_new_bots(ME, "daily", (THREE, OTHER), NOW)
    assert await store.list_workspaces(ME) == list(defaults())
    assert await store.list_workspaces(THEM) == list(defaults(STRANGER))


async def test_workspace_creation_limit_and_delete_preserve_data(store: WorkspaceStore) -> None:
    await store.ensure(ME, defaults(), NOW)
    with pytest.raises(InvalidSetting):
        await store.create(ME, defaults()[1], NOW)
    item = custom(0)
    for invalid in (
        replace(item, title=" " * 3),
        replace(item, title="x" * 21),
        replace(item, icon="url"),
        replace(item, idx=-1),
        replace(item, settings={"value": "a" * (512 * 1024)}),
        replace(item, bots=(WorkspaceBot(ONE),)),
    ):
        with pytest.raises(InvalidSetting):
            await store.create(ME, invalid, NOW)
    with pytest.raises(NotFound):
        await store.create(ME, custom(10), NOW)
    assert await store.create(ME, item, NOW) == item
    with pytest.raises(VersionConflict):
        await store.create(ME, replace(item, id=uid(101)), NOW)
    for i in range(1, 7):
        await store.create(ME, custom(i), NOW)
    outcomes = await asyncio.gather(
        store.create(ME, custom(7), NOW),
        store.create(ME, custom(8), NOW),
        return_exceptions=True,
    )
    assert sum(isinstance(x, LimitExceeded) for x in outcomes) == 1
    assert len(await store.list_workspaces(ME)) == 11
    await store.replace_bots(ME, item.id, 1, (WorkspaceBot(ONE),), NOW)
    with pytest.raises(VersionConflict):
        await store.delete(ME, item.id, 1)
    await store.delete(ME, item.id, 2)
    with pytest.raises(NotFound):
        await store.delete(ME, item.id, 2)
    assert await store.keys_for_bot(ME, ONE) == ("research",)
    assert await store.create(ME, item, NOW) == item


async def test_workspace_concurrent_edit_is_atomic(store: WorkspaceStore) -> None:
    await store.ensure(ME, defaults(), NOW)
    old = defaults()[0]
    outcomes = await asyncio.gather(
        store.update(ME, replace(old, title="New"), NOW),
        store.replace_bots(ME, old.id, 1, (), NOW),
        return_exceptions=True,
    )
    assert sum(isinstance(x, VersionConflict) for x in outcomes) == 1
    saved = (await store.list_workspaces(ME))[0]
    assert saved in outcomes and saved.version == 2
    assert (saved.title, saved.bots) in (("New", old.bots), ("research", ()))


async def test_fake_workspace_uses_the_same_transaction_as_scope_and_hub() -> None:
    events = InMemoryEventLog(FakeClock(NOW))
    store = FakeWorkspaceStore(events=events)
    scopes = InMemoryScopeStore(events, ids=lambda: uid(111))
    item = custom(0)
    await scopes.roots(ME, NOW)
    root = f"user:{OWNER}"
    hub = item.scope_id + "/project:hub"
    with pytest.raises(RuntimeError, match="rollback"):
        async with events.unit_of_work(ME) as work:
            await scopes.create(ME, root, "domain", item.key, item.title, NOW, work=work)
            await scopes.create(ME, item.scope_id, "project", "hub", "Chat", NOW, work=work)
            assert await store.create(ME, item, NOW, work=work) == item
            raise RuntimeError("rollback")
    assert await scopes.get(ME, item.scope_id) is None
    assert await scopes.get(ME, hub) is None
    assert await store.list_workspaces(ME) == []
    assert await events.list(ME) == []
    with pytest.raises(InvalidUnitOfWork):
        await store.create(ME, item, NOW, work=work)
    async with events.unit_of_work(THEM) as other:
        with pytest.raises(InvalidUnitOfWork):
            await store.create(ME, item, NOW, work=other)
    async with events.unit_of_work(ME) as work:
        with pytest.raises(InvalidUnitOfWork):
            await FakeWorkspaceStore().create(ME, item, NOW, work=work)
        await scopes.create(ME, root, "domain", item.key, item.title, NOW, work=work)
        await scopes.create(ME, item.scope_id, "project", "hub", "Chat", NOW, work=work)
        await store.create(ME, item, NOW, work=work)
    assert await scopes.get(ME, item.scope_id) is not None
    assert await scopes.get(ME, hub) is not None
    assert await store.list_workspaces(ME) == [item]


@pytest.mark.integration
async def test_workspace_uses_the_callers_scope_transaction_and_restricts_raw_delete(
    workspace_db: Database,
) -> None:
    store = PostgresWorkspaceStore(workspace_db)
    await store.ensure(ME, defaults(), NOW)
    await store.ensure(THEM, defaults(STRANGER), NOW)
    with pytest.raises(RuntimeError, match="rollback"):
        async with workspace_db.unit_of_work(ME) as work:
            await store.create(ME, custom(0), NOW, work=work)
            raise RuntimeError("rollback")
    with pytest.raises(InvalidUnitOfWork):
        await store.create(ME, custom(0), NOW, work=work)
    assert await store.list_workspaces(ME) == list(defaults())
    async with workspace_db.unit_of_work(THEM) as other:
        with pytest.raises(InvalidUnitOfWork):
            await store.create(ME, custom(0), NOW, work=other)
    await store.create(ME, custom(0), NOW)
    async with workspace_db.tenant_transaction(THEM) as conn:
        # Direct, unfiltered reads and deletes must still be constrained.
        assert await conn.fetchval("SELECT count(*) FROM public.workspaces") == 3
        assert await conn.fetchval("SELECT count(*) FROM public.workspace_bots") == 1
        assert await conn.execute("DELETE FROM public.workspaces") == "DELETE 0"
    assert await store.list_workspaces(ME) == [*defaults(), custom(0)]
    assert await store.list_workspaces(THEM) == list(defaults(STRANGER))


@pytest.mark.integration
async def test_workspace_activity_is_per_bot_and_uses_live_rows(
    workspace_db: Database, migrated_database: DatabaseUrls
) -> None:
    store = PostgresWorkspaceStore(workspace_db)
    await store.ensure(ME, defaults(), NOW)
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        for i, (bot, status) in enumerate(
            ((ONE, "queued"), (ONE, "running"), (ONE, "done"), (TWO, "queued"))
        ):
            conn.execute(
                """INSERT INTO public.tasks(id,owner_kind,owner_id,bot_id,title,status,
                     created_by,created_at,updated_at)
                    VALUES (%s,'user',%s,%s,'Task',%s,'{}',%s,%s)""",
                (uid(80 + i), OWNER, bot, status, NOW, NOW),
            )
        for i, enabled in enumerate((True, False)):
            conn.execute(
                """INSERT INTO public.triggers(id,owner_kind,owner_id,bot_id,name,kind,spec,
                    task_template,enabled,created_at,armed_at,updated_at)
                    VALUES (%s,'user',%s,%s,'Test','manual','{}','{}',%s,%s,%s,%s)""",
                (uid(90 + i), OWNER, ONE, enabled, NOW, NOW, NOW),
            )
    assert (await store.list_workspaces(ME))[0].bots == (WorkspaceBot(ONE, True, 0, 1, 1, 1),)


@pytest.mark.integration
def test_workspace_upgrade_preserves_existing_domains_and_downgrade_removes_only_preferences(
    database_urls: DatabaseUrls,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    with isolated_database(database_urls) as db:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", db.owner)
        command.upgrade(config, "0082")
        space = defaults()[0]
        with psycopg.connect(db.admin) as conn:
            conn.execute(
                "INSERT INTO public.scopes(id,owner_kind,owner_id,kind) VALUES(%s,'user',%s,'domain')",
                (space.scope_id, OWNER),
            )
        command.upgrade(config, "0083")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute("SELECT count(*) FROM public.workspaces").fetchone() == (0,)
            conn.execute(
                """INSERT INTO public.workspaces(owner_kind,owner_id,id,key,scope_id,title,icon,
                   idx,hidden,created_at,updated_at)
                   VALUES('user',%s,%s,'research',%s,'R','research',0,false,%s,%s)""",
                (OWNER, space.id, space.scope_id, NOW, NOW),
            )
        command.downgrade(config, "0082")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute(
                "SELECT id FROM public.scopes WHERE id=%s",
                (space.scope_id,),
            ).fetchall() == [(space.scope_id,)]


async def test_workspace_bot_override_scope_does_not_fall_back_to_unrelated_domains(
    store: WorkspaceStore,
) -> None:
    research, learning, daily = defaults()
    research = replace(research, settings={"routing.profile": "lab"})
    learning = replace(
        learning, settings={"routing.profile": "tutor"}, bots=(WorkspaceBot(ONE), WorkspaceBot(TWO))
    )
    daily = replace(daily, settings={"notify.channels": []})
    assert await store.settings_for_bot(ME, ONE) == {}
    await store.ensure(ME, (research, learning, daily), NOW)
    await store.ensure(THEM, defaults(STRANGER), NOW)
    root = f"user:{OWNER}"
    for path in (
        None,
        root,
        AGENT_SCOPES[OWNER, ONE],
        research.scope_id,
        research.scope_id + "/project:lab/task:run",
    ):
        selected = await store.settings_for_bot(ME, ONE, path)
        assert selected == research.settings
        selected.clear()
    for path in (learning.scope_id, learning.scope_id + "/project:math"):
        assert await store.settings_for_bot(ME, ONE, path) == learning.settings
        assert await store.settings_for_bot(ME, TWO, path) == learning.settings
    for path in (
        AGENT_SCOPES[OWNER, TWO],
        root + "/project:plain",
        daily.scope_id,
        research.scope_id + "-extra/project:demo",
        f"user:{STRANGER}/domain:research",
        f"group:{OWNER}",
        "",
    ):
        assert await store.settings_for_bot(ME, ONE, path) == {}
    assert await store.settings_for_bot(ME, TWO) == {}
    assert await store.settings_for_bot(THEM, ONE, research.scope_id) == {}
    assert await store.settings_for_bot(ME, OTHER) == {}
    assert not await store.automation_allowed(THEM, ONE, NOW)
    assert not await store.automation_allowed(ME, OTHER, NOW)
    await store.replace_bots(ME, research.id, 1, (), NOW)
    assert await store.settings_for_bot(ME, ONE) == {}
    assert await store.settings_for_bot(ME, ONE, research.scope_id) == {}
    assert await store.settings_for_bot(ME, ONE, learning.scope_id) == learning.settings


async def _usage(
    store: WorkspaceStore,
    request: pytest.FixtureRequest,
    entry: UsageEntry,
    ctx: TenantContext = ME,
) -> None:
    if isinstance(store, FakeWorkspaceStore):
        store.usage.append((ctx.user_id, entry))
    else:
        db = request.getfixturevalue("workspace_db")
        await PostgresUsageStore(db, PostgresEventLog(db, FakeClock(NOW))).record(ctx, entry)


async def test_automation_budget_per_workspace_inclusive_utc_and_unrelated_costs(
    store: WorkspaceStore, request: pytest.FixtureRequest
) -> None:
    assert await store.automation_allowed(ME, ONE, NOW)
    research, learning, daily = defaults()
    research = replace(
        research,
        settings={"budget.daily_cents": 100},
        bots=(WorkspaceBot(ONE, True), WorkspaceBot(TWO)),
    )
    learning = replace(learning, bots=(WorkspaceBot(THREE, True),))
    await store.ensure(ME, (research, learning, daily), NOW)
    start = NOW.replace(hour=0)
    usage = UsageEntry(
        start,
        uid(120),
        "user",
        "test",
        "ok",
        cost=Decimal("0.6"),
        currency="usd",
        bot_id=TWO,
        scope_id=research.scope_id + "/project:vision",
    )
    # Prior UTC day and another user cannot exhaust this budget.
    await _usage(store, request, replace(usage, ts=start - timedelta(microseconds=1)))
    await _usage(store, request, usage, THEM)
    await _usage(
        store, request, replace(usage, bot_id=THREE, scope_id=research.scope_id + "-other")
    )
    assert await store.automation_allowed(ME, ONE, NOW)
    # Same scope and membership counts just once, anonymous scope calls still count.
    await _usage(store, request, usage)
    await _usage(store, request, replace(usage, cost=Decimal("0.399999"), bot_id=None))
    assert await store.automation_allowed(ME, ONE, NOW)
    await _usage(store, request, replace(usage, cost=Decimal("0.000001"), scope_id=None))
    assert not await store.automation_allowed(ME, ONE, NOW)
    assert not await store.automation_allowed(ME, TWO, NOW)
    assert await store.automation_allowed(ME, THREE, NOW)
    assert await store.automation_allowed(ME, ONE, start + timedelta(days=1))


@pytest.mark.parametrize("currency", [None, "cny"])
async def test_automation_cost_unknown_or_mixed_is_not_zero(
    store: WorkspaceStore, request: pytest.FixtureRequest, currency: str | None
) -> None:
    research, learning, daily = defaults()
    learning = replace(
        learning,
        bots=(WorkspaceBot(ONE), WorkspaceBot(TWO, True)),
        hidden=True,
        settings={"budget.daily_cents": 5},
    )
    await store.ensure(ME, (research, learning, daily), NOW)
    entry = UsageEntry(
        NOW,
        uid(120),
        "user",
        "test",
        "ok",
        bot_id=TWO,
        currency=currency,
        cost=None if currency is None else Decimal("0.01"),
    )
    await _usage(store, request, entry)
    assert not await store.automation_allowed(ME, ONE, NOW)
    saved = await store.update(ME, replace(learning, settings={}), NOW)
    assert await store.automation_allowed(ME, ONE, NOW)
    await store.update(ME, replace(saved, settings={"automation.paused": True}), NOW)
    assert not await store.automation_allowed(ME, ONE, NOW)


@pytest.mark.integration
async def test_workspace_bot_settings_and_automation_use_existing_transaction(
    workspace_db: Database,
) -> None:
    store = PostgresWorkspaceStore(workspace_db)
    await store.ensure(ME, defaults(), NOW)
    async with workspace_db.unit_of_work(ME) as unit:
        conn = unit.connection_for(workspace_db, ME)
        await conn.execute(
            "UPDATE public.workspaces SET settings=$1 WHERE owner_id=$2 AND key='research'",
            {"automation.paused": True},
            OWNER,
        )
        assert await store.settings_for_bot(ME, ONE, work=unit) == {"automation.paused": True}
        assert not await store.automation_allowed(ME, ONE, NOW, work=unit)
        with pytest.raises(InvalidUnitOfWork):
            await store.settings_for_bot(THEM, OTHER, work=unit)
    with pytest.raises(InvalidUnitOfWork):
        await store.automation_allowed(ME, ONE, NOW, work=unit)
