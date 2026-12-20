"""Duty routing is recorded before dispatch, with a single lease-fenced executor."""

import asyncio
from dataclasses import replace
from datetime import timedelta

import pytest
from test_duty_store import ALICE, BOB, BOT, DRAFT, DUTY, LEASE, LEASE_2, NOW, TASK
from test_duty_store import pg_duties as pg_duties
from test_duty_store import store as store
from test_duty_store import task_db as task_db

from mantle.substrate.duties_protocol import DutyConflict, DutyNotFound, DutyStore, DutyTask


async def claimed_task(tasks: DutyStore) -> DutyTask:
    await tasks.assign(ALICE, DUTY, BOT, NOW)
    with pytest.raises(DutyConflict):
        await tasks.create(ALICE, replace(DRAFT, executor={"kind": "native"}))
    await tasks.create(ALICE, DRAFT)
    return await tasks.claim(ALICE, TASK, LEASE, NOW)


async def test_execution_route_hidden_from_other_tenants_and_fenced(store: DutyStore) -> None:
    await claimed_task(store)
    with pytest.raises(DutyNotFound):
        await store.record_execution(BOB, TASK, LEASE, "agent_missing", NOW)
    with pytest.raises(DutyConflict):
        await store.record_execution(ALICE, TASK, LEASE_2, "local_agent", NOW)
    with pytest.raises(DutyConflict):
        await store.record_execution(ALICE, TASK, LEASE, "device_offline", NOW + timedelta(days=1))
    assert (await store.get(ALICE, TASK)).executor is None
    await store.record_execution(ALICE, TASK, LEASE, "device_offline", NOW)
    await store.finish(ALICE, TASK, LEASE, "failed", None, NOW)
    assert (await store.get(ALICE, TASK)).executor == {
        "kind": "native",
        "attempt": 1,
        "at": NOW.isoformat(),
        "fallback_from": "local_agent",
        "billable": True,
        "reason": "device_offline",
    }


async def test_resumed_local_job_can_only_run_locally(store: DutyStore) -> None:
    await claimed_task(store)
    previous = await store.record_execution(ALICE, TASK, LEASE, "local_agent", NOW)
    await store.finish(ALICE, TASK, LEASE, "waiting", None, NOW)
    await store.claim(ALICE, TASK, LEASE_2, NOW)
    with pytest.raises(DutyConflict):
        await store.record_execution(ALICE, TASK, LEASE_2, "device_offline", NOW)
    current = await store.record_execution(ALICE, TASK, LEASE_2, "local_agent", NOW)
    assert current.executor == previous.executor


async def test_single_execution_route_across_racing_preflights(store: DutyStore) -> None:
    await claimed_task(store)
    results = await asyncio.gather(
        store.record_execution(ALICE, TASK, LEASE, "local_agent", NOW),
        store.record_execution(ALICE, TASK, LEASE, "agent_missing", NOW),
        return_exceptions=True,
    )
    assert sum(isinstance(r, DutyConflict) for r in results) == 1
    loaded = await store.get(ALICE, TASK)
    assert loaded in results
