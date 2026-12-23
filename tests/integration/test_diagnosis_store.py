"""Diagnostic reservations are bound to stored facts and shared by all project runs."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_duty_store import ALICE, BOB, BOT, FOREIGN, NOW, OTHER
from test_duty_store import pg_duties as pg_duties
from test_duty_store import task_db as task_db

from mantle.substrate.database import Database
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.duties_fakes import InMemoryDutyStore
from mantle.substrate.duties_protocol import (
    DIAGNOSE,
    DutyBudgetExceeded,
    DutyConflict,
    DutyDuplicate,
    DutyNotFound,
    DutyStore,
    DutyTask,
)
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.experiments_protocol import ExperimentDraft
from mantle.substrate.research_events import PostgresEventStore
from mantle.substrate.research_events_protocol import Event

PROJECT = f"user:{ALICE.user_id}/project:research"
SECOND = f"user:{ALICE.user_id}/project:next"
FOREIGN_PROJECT = f"user:{BOB.user_id}/project:research"
RUN = UUID(int=71301)
FP = "1c23456789ab"


def _event(i: int) -> Event:
    return Event(
        UUID(int=72000 + i),
        SECOND if i == 13 else PROJECT,
        "exp.run.custom",
        "sdk",
        run_id=RUN if i != 11 else None,
        fingerprint=FP if i in (0, 1, 13) else None,
    )


def _task(i: int, now: datetime = NOW, tokens: int = 100) -> DutyTask:
    event = _event(i)
    return DutyTask(
        UUID(int=73000 + i),
        BOT,
        DIAGNOSE,
        {
            "event_id": str(event.id),
            "run_id": str(event.run_id) if event.run_id else None,
            "fingerprint": event.fingerprint,
            "project": event.scope_id,
        },
        {"reserved_tokens": tokens},
        now,
    )


@pytest.fixture
async def pg_research_duties(
    pg_duties: PostgresDutyStore, task_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[DutyStore]:
    try:
        await PostgresExperimentStore(task_db).create(
            ALICE, ExperimentDraft(RUN, "vision", "seed", {}, ()), NOW
        )
        events = PostgresEventStore(task_db)
        for i in range(14):
            await events.add(ALICE, _event(i), NOW)
        yield pg_duties
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("DELETE FROM public.research_events WHERE owner_id=%s", (ALICE.user_id,))
            conn.execute("DELETE FROM public.experiments WHERE owner_id=%s", (ALICE.user_id,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def diagnoses(request: pytest.FixtureRequest) -> DutyStore:
    if request.param == "postgres":
        pg: DutyStore = request.getfixturevalue("pg_research_duties")
        return pg
    fake = InMemoryDutyStore({ALICE.user_id: {BOT, OTHER}, BOB.user_id: {FOREIGN}})
    for i in range(14):
        event = _event(i)
        fake.events[ALICE.user_id, event.id] = event
    return fake


async def test_diagnoses_isolate_and_validate_event_facts(diagnoses: DutyStore) -> None:
    await diagnoses.assign(ALICE, DIAGNOSE, BOT, NOW)
    await diagnoses.assign(BOB, DIAGNOSE, FOREIGN, NOW)
    task = _task(0)
    with pytest.raises(DutyNotFound):
        await diagnoses.create(
            BOB, replace(task, bot_id=FOREIGN, subject={**task.subject, "project": FOREIGN_PROJECT})
        )
    for field, value in (
        ("project", SECOND),
        ("project", FOREIGN_PROJECT),
        ("project", PROJECT + "/**"),
        ("event_id", str(OTHER)),
        ("run_id", None),
        ("fingerprint", None),
        ("fingerprint", "deadbeefcafe"),
        ("unexpected", "text"),
    ):
        with pytest.raises(DutyNotFound):
            await diagnoses.create(ALICE, replace(task, subject={**task.subject, field: value}))
    for tokens in (False, True, 8001, 0, -1, "100", None):
        with pytest.raises(DutyConflict):
            await diagnoses.create(ALICE, replace(task, input={"reserved_tokens": tokens}))
    assert not await diagnoses.diagnoses(ALICE, PROJECT)
    await diagnoses.create(ALICE, task)
    await diagnoses.create(ALICE, _task(11, NOW + timedelta(seconds=1)))
    await diagnoses.create(ALICE, _task(13))
    assert await diagnoses.diagnoses(ALICE, PROJECT, RUN) == [task]
    assert await diagnoses.diagnoses(ALICE, PROJECT) == [
        _task(11, NOW + timedelta(seconds=1)),
        task,
    ]
    assert await diagnoses.diagnoses(ALICE, SECOND) == [_task(13)]
    assert not await diagnoses.diagnoses(BOB, FOREIGN_PROJECT, RUN)
    with pytest.raises(DutyNotFound):
        await diagnoses.diagnoses(BOB, PROJECT)
    with pytest.raises(DutyNotFound):
        await diagnoses.diagnoses(ALICE, PROJECT + "/**")


async def test_diagnosis_deduplication_survives_replacement(diagnoses: DutyStore) -> None:
    await diagnoses.assign(ALICE, DIAGNOSE, BOT, NOW)
    await diagnoses.create(ALICE, _task(0))
    await diagnoses.assign(ALICE, DIAGNOSE, OTHER, NOW)
    with pytest.raises(DutyDuplicate):
        await diagnoses.create(
            ALICE, replace(_task(0, NOW + timedelta(days=2)), bot_id=OTHER, id=UUID(int=73900))
        )
    with pytest.raises(DutyDuplicate):
        await diagnoses.create(
            ALICE, replace(_task(1, NOW + timedelta(seconds=3599)), bot_id=OTHER)
        )
    later = replace(_task(1, NOW + timedelta(hours=1)), bot_id=OTHER)
    assert await diagnoses.create(ALICE, later) == later


async def test_diagnosis_concurrent_duplicate_and_ten_per_day(diagnoses: DutyStore) -> None:
    await diagnoses.assign(ALICE, DIAGNOSE, BOT, NOW)
    results = await asyncio.gather(
        *(diagnoses.create(ALICE, _task(i)) for i in (0, 1)), return_exceptions=True
    )
    assert sum(isinstance(r, DutyTask) for r in results) == 1
    assert sum(isinstance(r, DutyDuplicate) for r in results) == 1
    for i in range(2, 10):
        await diagnoses.create(ALICE, _task(i))
    results = await asyncio.gather(
        *(diagnoses.create(ALICE, _task(i)) for i in (10, 11)), return_exceptions=True
    )
    assert sum(isinstance(r, DutyTask) for r in results) == 1
    assert sum(isinstance(r, DutyBudgetExceeded) for r in results) == 1
    assert len(await diagnoses.diagnoses(ALICE, PROJECT)) == 10
    await diagnoses.create(ALICE, _task(13))
    await diagnoses.create(ALICE, _task(12, NOW + timedelta(days=1)))


async def test_research_token_window_is_atomic_and_project_scoped(diagnoses: DutyStore) -> None:
    await diagnoses.assign(ALICE, DIAGNOSE, BOT, NOW)
    for i in range(2, 8):
        await diagnoses.create(ALICE, _task(i, tokens=8000))
    results = await asyncio.gather(
        *(diagnoses.create(ALICE, _task(i, tokens=2000)) for i in (8, 9)), return_exceptions=True
    )
    assert sum(isinstance(r, DutyTask) for r in results) == 1
    assert sum(isinstance(r, DutyBudgetExceeded) for r in results) == 1
    with pytest.raises(DutyBudgetExceeded):
        await diagnoses.create(ALICE, _task(10, NOW + timedelta(hours=24, microseconds=-1), 1))
    await diagnoses.create(ALICE, _task(13, tokens=8000))
    await diagnoses.create(ALICE, _task(10, NOW + timedelta(hours=24), 8000))
