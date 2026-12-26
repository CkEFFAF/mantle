"""Work of a duty ends soon after the owner stops it, and never because one look failed."""

import asyncio
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import pytest

from mantle.core.tenancy import TenantContext
from mantle.gateway import duty_jobs
from mantle.substrate.duties_protocol import DutyConflict, DutyNotFound, DutyStore

ME, TASK = TenantContext(UUID(int=1)), UUID(int=2)


class Looks:
    def __init__(self, *states: str | Exception) -> None:
        self.states = list(states)

    async def get(self, ctx: TenantContext, task_id: UUID) -> Any:
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        if isinstance(state, Exception):
            raise state
        return SimpleNamespace(status=state)


@pytest.fixture(autouse=True)
def _soon(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(duty_jobs, "STOP_CHECK_S", 0.01)


def _store(*states: str | Exception) -> DutyStore:
    return cast(DutyStore, Looks(*states))


@pytest.mark.parametrize("state", ["cancelled", DutyNotFound()])
async def test_stopped_or_removed_work_is_cancelled(state: str | Exception) -> None:
    ended = asyncio.Event()

    async def work() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            ended.set()

    with pytest.raises(DutyConflict):
        await duty_jobs._unless_stopped(_store("running", state), ME, TASK, work())
    assert ended.is_set()


async def test_a_failed_look_does_not_end_the_work() -> None:
    async def work() -> str:
        await asyncio.sleep(0.05)
        return "draft"

    store = _store(OSError("down"), "running")
    assert await duty_jobs._unless_stopped(store, ME, TASK, work()) == "draft"


async def test_errors_and_the_time_limit_pass_through() -> None:
    async def broken() -> None:
        raise DutyConflict

    with pytest.raises(DutyConflict):
        await duty_jobs._unless_stopped(_store("running"), ME, TASK, broken())

    ended = asyncio.Event()

    async def slow() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            ended.set()

    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.03):
            await duty_jobs._unless_stopped(_store("running"), ME, TASK, slow())
    assert ended.is_set()
