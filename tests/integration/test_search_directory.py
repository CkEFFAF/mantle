"""Directory lookups on both implementations and browser-only, ranked global results."""

import asyncio
import json
from datetime import timedelta
from pathlib import Path
from time import perf_counter

import pytest
from httpx2 import AsyncClient
from test_group_store import EDITOR, OWNER, STRANGER, USERS, Groups, _team
from test_group_store import group_db as group_db
from test_group_store import groups as groups
from test_library import ROOT, put
from test_library import libraries as libraries
from test_library import library_db as library_db
from test_realtime_socket import USERS as HTTP_USERS
from test_realtime_socket import _gateway, _login_users
from test_realtime_socket import users as users
from test_task_store import ALICE, BOB
from test_task_store import task_db as task_db
from test_task_store import world as world

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.files.service import Library
from mantle.gateway.routes.search import Stores
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.groups import PostgresGroupStore
from mantle.substrate.library import PostgresLibraryStore
from mantle.substrate.search import PostgresDirectory
from mantle.substrate.search_fakes import FakeDirectory
from mantle.substrate.search_protocol import Match


async def test_directory_task_and_bot_names_are_private_and_ranked(world, request):
    alice = await world.bot(ALICE, "papers")
    bob = await world.bot(BOB, "papers")
    first = await world.task(ALICE, alice, "Review 100%")
    recent = await world.task(ALICE, alice, "Review 100% weekly")
    await world.task(BOB, bob, "Hidden")
    if isinstance(world.bots, PostgresBotStore):
        store = PostgresDirectory(request.getfixturevalue("task_db"))
    else:
        store = FakeDirectory()
        for ctx, bot in ((ALICE, alice), (BOB, bob)):
            store.entries[(ctx.user_id, "bot")] = [
                Match(bot, "bot", "Papers", "papers", world.clock.now())
            ]
        store.entries[(ALICE.user_id, "task")] = [
            Match(first, "root", "Review 100%", "", world.clock.now() - timedelta(seconds=1)),
            Match(recent, "root", "Review 100% weekly", "", world.clock.now()),
        ]
    assert [m.id for m in await store.lookup(ALICE, "task", "review 100%", 1)] == [first]
    assert [m.id for m in await store.lookup(ALICE, "task", "%", 5)] == [recent, first]
    assert not await store.lookup(ALICE, "task", "_", 5)
    assert not await store.lookup(BOB, "task", "review", 5)
    assert not await store.lookup(ALICE, "task", "hidden", 5)
    assert [m.id for m in await store.lookup(ALICE, "bot", "PAPER", 1)] == [alice]
    assert [m.id for m in await store.lookup(BOB, "bot", "paper", 1)] == [bob]
    with pytest.raises(ValueError):
        await store.lookup(ALICE, "bot", "  ", 1)


async def test_directory_files_match_paths_within_live_trees_only(libraries):
    lib, other, clock = libraries
    folder = await lib.create(ROOT, "论文")
    sub = await lib.create(ROOT, "2026", parent=folder.id)
    file = await put(lib, "École数据STRAẞE.xlsx", b"test", parent=sub.id)
    path = "/论文/2026/École数据STRAẞE.xlsx"
    if isinstance(lib.store, PostgresLibraryStore):
        store = PostgresDirectory(lib.store.db)
    else:
        store = FakeDirectory()
        store.entries[(lib.user, "file")] = [
            Match(file.id, ROOT, file.name, path, file.updated_at, path)
        ]
    for q in ("论文/2026", "数据", "XLSX", "éCOLE", "straße"):
        rows = await store.lookup(lib.ctx, "file", q, 20)
        assert [(row.path, row.id) for row in rows] == [(path, file.id)]
        assert not await store.lookup(other.ctx, "file", q, 20)
    await lib.change(folder.id, 1, action="delete")
    if isinstance(store, FakeDirectory):
        store.entries.clear()
    assert not await store.lookup(lib.ctx, "file", "数据", 20)


async def test_peer_names_require_visible_groups_and_deduplicate_before_limit(groups, request):
    first = await _team(groups, 1832)
    second = await _team(groups, 1833)
    groups.clock.advance(timedelta(minutes=2))
    third = await _team(groups, 1834)
    if isinstance(groups.store, PostgresGroupStore):
        directory = PostgresDirectory(request.getfixturevalue("group_db"))
    else:
        directory = FakeDirectory()
        owner = await groups.context(OWNER)
        directory.entries[(OWNER, "user")] = [
            Match(member.user_id, f"group:{team}", member.username, "", member.updated_at)
            for team in (third, second, first)
            for member in await groups.store.list_members(owner, team)
        ]
    assert not await directory.lookup(TenantContext(OWNER), "user", "g18", 3)
    for visible, expected in (((second, first), first), ((first, second, third), third)):
        matches = await directory.lookup(TenantContext(OWNER, visible), "user", "g18", 2)
        assert {match.title for match in matches} == {"g18_editor", "g18_viewer"}
        assert {match.scope_id for match in matches} == {f"group:{expected}"}


@pytest.mark.integration
async def test_people_only_sees_self_and_current_group_members(group_db):
    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(group_db, clock)
    groups = Groups(PostgresGroupStore(group_db, events), events, clock)
    store = Stores(group_db, clock, expanded=True)
    teams = [await _team(groups, number) for number in (1830, 1831)]
    me = await groups.context(OWNER)
    matches = await store.lookup(me, "user", "g18", 30)
    assert len(matches) == 3 and len({item.id for item in matches}) == 3
    assert EDITOR in {item.id for item in matches} and STRANGER not in {item.id for item in matches}
    assert not await store.lookup(await groups.context(STRANGER), "user", USERS[OWNER], 20)
    assert all("@" not in item.title and not item.snippet for item in matches)
    stale = await groups.context(EDITOR)
    for team in teams:
        await groups.store.remove_member(me, team, EDITOR, clock.now())
    assert not await store.lookup(stale, "user", USERS[OWNER], 20)
    assert not await store.lookup(me, "user", USERS[EDITOR], 20)


@pytest.mark.integration
async def test_global_search_browser_mixing_limits_deadline_and_isolation(
    migrated_database, users, tmp_path, monkeypatch
):
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, documents=True) as server,
    ):
        base, app = server
        owner, other = await _login_users(migrated_database, server, http)
        headers = {"Cookie": owner.cookie}
        state = app.state
        database = await state.databases.get()
        user = next(iter(HTTP_USERS))
        clock = state.library_clock
        lib = Library(
            PostgresLibraryStore(database, clock),
            state.library_objects,
            state.library_staging,
            TenantContext(user),
            clock,
            state.library_ids,
            state.library_quota,
        )
        item = await put(lib, "ws_alice.xlsx", b"test")
        url = base + "/v1/search"
        assert (await http.get(url, params={"q": "alice"})).status_code == 401
        for query in (
            {"q": " "},
            {"q": "\0"},
            {"q": "a", "kinds": "secret"},
            {"q": "a", "limit": 0},
        ):
            assert (await http.get(url, params=query, headers=headers)).status_code == 422
        q = {"q": "ws_alice"}
        hidden = await http.get(url, params=q, headers={"Cookie": other.cookie})
        assert hidden.json()["items"] == []
        times = []
        for _ in range(20):
            start = perf_counter()
            result = await http.get(url, params=q, headers=headers)
            times.append((perf_counter() - start) * 1000)
            assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
            assert not result.json()["partial"], (result.json()["timed_out"], times[-1])
            assert result.json()["items"][-1]["trust"] == "untrusted"
            assert [row["id"] for row in result.json()["items"]] == [str(user), str(item.id)]
        p95 = sorted(times)[18]
        budget = json.loads(
            (Path(__file__).resolve().parents[2] / "bench/budgets.json").read_text("utf8")
        )
        print(f"global search p95 {p95:.1f}ms")
        assert p95 < budget["search"]["p95_ms"]
        limited = await http.get(url, params={**q, "limit": 1}, headers=headers)
        assert len(limited.json()["items"]) == 1
        original = Stores.lookup

        async def slow(self, tenant, kind, query, limit):
            if kind == "user":
                await asyncio.Event().wait()
            return await original(self, tenant, kind, query, limit)

        monkeypatch.setattr(Stores, "lookup", slow)
        reply = await http.get(url, params={**q, "kinds": ["user", "file"]}, headers=headers)
        assert reply.json()["partial"] and reply.json()["timed_out"] == ["user"]
        assert [row["id"] for row in reply.json()["items"]] == [str(item.id)]
