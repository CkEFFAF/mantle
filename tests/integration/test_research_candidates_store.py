"""R-12: a live bot may suggest a change, only the owner may adopt it as a draft."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from itertools import count
from unittest.mock import AsyncMock

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from research_fixtures import NOW, uid
from test_task_store import ALICE, BOB
from test_task_store import task_db as task_db

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.substrate.actions import PostgresActionStore
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_protocol import EventLog
from mantle.substrate.research_audit import research_actor
from mantle.substrate.research_candidates import PostgresCandidateStore
from mantle.substrate.research_candidates_fakes import InMemoryCandidateStore
from mantle.substrate.research_candidates_protocol import (
    Candidate,
    CandidateConflict,
    CandidateNotFound,
    CandidateStore,
    InvalidCandidate,
)
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import RUN_LEASE_SECONDS, TaskDraft

ROOT = f"user:{ALICE.user_id}"
DOMAIN = ROOT + "/domain:research"
PROJECT = ROOT + "/project:vision"
NESTED = DOMAIN + "/project:tail"
UNBOUND = ROOT + "/project:unbound"
BOT, RUN, TASK = uid(711), uid(712), uid(713)
NESTED_RUN = uid(725)
EXPIRES = NOW + timedelta(seconds=RUN_LEASE_SECONDS)
DRAFT = Candidate(
    uid(714),
    PROJECT,
    BOT,
    RUN,
    "research.idea.create",
    {"title": "Private suggestion", "slug": "vision"},
    NOW,
)


@pytest.fixture
async def candidate_db(
    task_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    log = PostgresEventLog(task_db, FakeClock(SystemClock().now()))
    draft = BotDraft(
        BOT, "researcher", "Researcher", "#4f46e5", sample_template(), projects=(PROJECT, NESTED)
    )
    await PostgresBotStore(task_db, log).create(ALICE, draft, NOW)
    async with task_db.tenant_transaction(ALICE) as conn:
        for scope, kind, parent in (
            (DOMAIN, "domain", ROOT),
            (NESTED, "project", DOMAIN),
            (NESTED + "/task:notes", "task", NESTED),
            (PROJECT, "project", ROOT),
            (UNBOUND, "project", ROOT),
        ):
            await conn.execute(
                """INSERT INTO public.scopes(id,owner_kind,owner_id,kind,parent_id)
                VALUES ($1,'user',$2,$3,$4)""",
                scope,
                ALICE.user_id,
                kind,
                parent,
            )
    tasks = PostgresTaskStore(task_db, log)
    for task, run, scope in ((TASK, RUN, PROJECT), (uid(726), NESTED_RUN, NESTED + "/task:notes")):
        await tasks.create(
            ALICE, TaskDraft(task, BOT, "Review", {"kind": "user"}, scope_id=scope), NOW
        )
        assert await tasks.start_next(ALICE, BOT, run, NOW, user_limit=3)
        assert await tasks.claim_run(ALICE, run, NOW, epoch=0)
    serial = count(750)
    task_db.action_ids = lambda: uid(next(serial))
    try:
        yield task_db
    finally:
        task_db.action_ids = None
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("DELETE FROM public.action_log WHERE owner_id=%s", (ALICE.user_id,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> CandidateStore:
    if request.param == "postgres":
        db = request.getfixturevalue("candidate_db")
        return PostgresCandidateStore(db, PostgresEventLog(db, FakeClock(SystemClock().now())))
    fake = InMemoryCandidateStore()
    fake.activate(ALICE, PROJECT, BOT, RUN, 0, 1, EXPIRES)
    fake.activate(ALICE, NESTED, BOT, NESTED_RUN, 0, 1, EXPIRES)
    return fake


async def _propose(store: CandidateStore, draft: Candidate = DRAFT) -> Candidate:
    return await store.propose(ALICE, draft, lease_epoch=0, bot_version=1)


async def test_live_run_and_project_are_required_for_new_proposals(store: CandidateStore) -> None:
    for invalid in (
        replace(DRAFT, scope_id=UNBOUND),
        replace(DRAFT, scope_id=DOMAIN),
        replace(DRAFT, scope_id=NESTED),
        replace(DRAFT, bot_id=uid(720)),
        replace(DRAFT, run_id=uid(721)),
        replace(DRAFT, created_at=EXPIRES),
    ):
        with pytest.raises(CandidateNotFound):
            await _propose(store, invalid)
    for epoch, version in ((1, 1), (0, 2)):
        with pytest.raises(CandidateNotFound):
            await store.propose(ALICE, DRAFT, lease_epoch=epoch, bot_version=version)
    assert not await store.candidates(ALICE, PROJECT)
    for scope, id_, run in ((PROJECT, DRAFT.id, RUN), (NESTED, uid(722), NESTED_RUN)):
        row = replace(DRAFT, id=id_, scope_id=scope, run_id=run)
        assert await _propose(store, row) == row
        assert await store.candidates(ALICE, scope) == [row]


async def test_tenant_and_same_owner_project_isolation(store: CandidateStore) -> None:
    await _propose(store)
    with pytest.raises(CandidateNotFound):
        await store.propose(BOB, DRAFT, lease_epoch=0, bot_version=1)
    with pytest.raises(CandidateNotFound):
        await store.propose(
            BOB,
            replace(DRAFT, scope_id=f"user:{BOB.user_id}/project:vision"),
            lease_epoch=0,
            bot_version=1,
        )
    for ctx, scope in ((BOB, PROJECT), (ALICE, NESTED)):
        assert await store.candidates(ctx, scope) == []
        with pytest.raises(CandidateNotFound):
            await store.get(ctx, scope, DRAFT.id)
        with pytest.raises(CandidateNotFound):
            await store.decide(ctx, scope, DRAFT.id, "accepted", 1, NOW)
    assert await store.get(ALICE, PROJECT, DRAFT.id) == DRAFT


async def test_replay_and_racing_decisions_are_single_use(store: CandidateStore) -> None:
    duplicates = await asyncio.gather(
        _propose(store),
        _propose(
            store,
            replace(DRAFT, id=uid(723), proposal={"slug": "vision", "title": "Private suggestion"}),
        ),
    )
    first = duplicates[0]
    assert duplicates == [first, first]
    assert await store.candidates(ALICE, PROJECT, "pending") == [first]
    with pytest.raises(CandidateConflict):
        await store.decide(ALICE, PROJECT, first.id, "accepted", 2, NOW)
    with pytest.raises(CandidateConflict):
        await _propose(store, replace(first, proposal={"title": "Changed"}))
    values = await asyncio.gather(
        store.decide(ALICE, PROJECT, first.id, "accepted", 1, NOW),
        store.decide(ALICE, PROJECT, first.id, "rejected", 1, NOW),
        return_exceptions=True,
    )
    [decided] = [v for v in values if isinstance(v, Candidate)]
    assert sum(isinstance(v, CandidateConflict) for v in values) == 1
    assert decided.version == 2 and decided.decided_at == NOW and decided.status != "pending"
    assert await _propose(store, replace(first, id=uid(724))) == decided
    assert await store.candidates(ALICE, PROJECT, decided.status) == [decided]
    assert await store.candidates(ALICE, PROJECT, "pending") == []
    decided.proposal.clear()
    assert (await store.get(ALICE, PROJECT, first.id)).proposal == DRAFT.proposal


async def test_forbidden_execution_fields_and_unbounded_content_never_persist(
    store: CandidateStore,
) -> None:
    for invalid in (
        replace(DRAFT, tool="research.ideas"),
        replace(DRAFT, status="accepted"),
        replace(DRAFT, tool="research.queue.submit", proposal={"command": "sensitive"}),
        replace(DRAFT, proposal={"options": [{"env": {"a": "sensitive"}}]}),
        replace(DRAFT, proposal={"options": {"api_key": "sensitive"}}),
        replace(DRAFT, proposal={"note": "x" * 65536}),
        replace(DRAFT, proposal={"value": float("nan")}),
    ):
        with pytest.raises(InvalidCandidate):
            await _propose(store, invalid)
    assert not await store.candidates(ALICE, PROJECT)
    assert DRAFT.proposal["title"] not in repr(DRAFT)


@pytest.mark.integration
async def test_cancellation_and_bot_project_removal_revoke_live_writes(
    candidate_db: Database,
) -> None:
    store = PostgresCandidateStore(candidate_db)
    async with candidate_db.tenant_transaction(ALICE) as conn:
        await conn.execute("UPDATE public.scopes SET status='archived' WHERE id=$1", PROJECT)
        await conn.execute(
            "UPDATE public.bots SET projects=ARRAY[$2::text] WHERE id=$1", BOT, PROJECT
        )
    for scope, run in ((PROJECT, RUN), (NESTED, NESTED_RUN)):
        with pytest.raises(CandidateNotFound):
            await _propose(store, replace(DRAFT, scope_id=scope, run_id=run))
    async with candidate_db.tenant_transaction(ALICE) as conn:
        await conn.execute("UPDATE public.scopes SET status='active' WHERE id=$1", PROJECT)
        await conn.execute(
            "UPDATE public.runs SET status='cancelled',ended_at=$2 WHERE id=$1", RUN, NOW
        )
    with pytest.raises(CandidateNotFound):
        await _propose(store)


@pytest.mark.integration
async def test_adoption_does_not_execute_and_events_only_contain_candidate_id(
    candidate_db: Database,
) -> None:
    clock = FakeClock(SystemClock().now())
    log = PostgresEventLog(candidate_db, clock)
    store = PostgresCandidateStore(candidate_db, log)
    candidate = replace(
        DRAFT,
        tool="research.queue.submit",
        proposal={"variant": "private/v1", "resources": {"gpus": 1}},
    )
    with research_actor(clock, "bot", BOT):
        await _propose(store, candidate)
        await _propose(store, candidate)
    with research_actor(clock, "user"):
        await store.decide(ALICE, PROJECT, candidate.id, "accepted", 1, NOW)
    entries = await PostgresActionStore(candidate_db).page(
        ALICE, scope=PROJECT, actor=None, before=None, limit=10
    )
    assert [(r.action, r.actor, r.actor_id) for r in entries] == [
        ("research.candidate.accept", "user", ALICE.user_id),
        ("research.candidate.propose", "bot", BOT),
    ]
    assert all(not e.undoable for e in entries)
    assert [(e.type, e.payload) for e in await log.list(ALICE, scope_id=PROJECT)] == [
        ("research.candidate.changed", {"id": str(candidate.id)})
    ] * 2
    async with candidate_db.tenant_transaction(ALICE) as conn:
        assert not await conn.fetch(
            "SELECT id FROM public.research_queue_items WHERE owner_id=$1", ALICE.user_id
        )
        assert "private/v1" not in str(
            await conn.fetch("SELECT * FROM public.action_log WHERE owner_id=$1", ALICE.user_id)
        )


@pytest.mark.integration
async def test_outbox_failure_and_outer_abort_leave_no_partial_state(
    candidate_db: Database,
) -> None:
    unavailable = AsyncMock(spec=EventLog)
    unavailable.append.side_effect = RuntimeError("outbox unavailable")
    broken = PostgresCandidateStore(candidate_db, unavailable)
    with pytest.raises(RuntimeError):
        await _propose(broken)
    store = PostgresCandidateStore(candidate_db)
    with pytest.raises(RuntimeError):
        async with candidate_db.unit_of_work(ALICE) as unit:
            await store.propose(ALICE, DRAFT, lease_epoch=0, bot_version=1, work=unit)
            raise RuntimeError("abort")
    assert not await store.candidates(ALICE, PROJECT)
    await _propose(store)
    with pytest.raises(RuntimeError):
        await broken.decide(ALICE, PROJECT, DRAFT.id, "accepted", 1, NOW)
    assert await store.get(ALICE, PROJECT, DRAFT.id) == DRAFT


async def test_what_counted_without_the_owner_says_so(store: CandidateStore) -> None:
    saved = await _propose(store)
    with pytest.raises(InvalidCandidate):
        await store.decide(ALICE, PROJECT, saved.id, "rejected", 1, NOW, auto=True)
    done = await store.decide(ALICE, PROJECT, saved.id, "accepted", 1, NOW, auto=True)
    assert done.auto and done.status == "accepted"
    assert (await store.get(ALICE, PROJECT, saved.id)).auto
