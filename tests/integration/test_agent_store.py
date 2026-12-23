from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest
from test_device_access_store import ALICE, BOB, LAPTOP, NOW, RUN_ID, _running
from test_device_access_store import access_db as access_db

from mantle.substrate.agents import PostgresAgentStore
from mantle.substrate.agents_fakes import InMemoryAgentStore
from mantle.substrate.agents_protocol import Adapter, AgentMissing, AgentSession, AgentStore
from mantle.substrate.database import Database
from mantle.substrate.device_access import PostgresDeviceAccessStore


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def session_db(request: pytest.FixtureRequest) -> Database | None:
    return request.getfixturevalue("access_db") if request.param == "postgres" else None


@pytest.fixture
async def agents(session_db: Database | None) -> AgentStore:
    if session_db:
        await _running(PostgresDeviceAccessStore(session_db))
        return PostgresAgentStore(session_db)
    return InMemoryAgentStore(
        lambda ctx, d: ctx == ALICE and d == LAPTOP,
        lambda ctx, s: ctx == ALICE and s.run_id == RUN_ID and s.lease_epoch == 0,
    )


async def test_installs_and_metering_are_tenant_bound_and_fenced(agents: AgentStore) -> None:
    agent = Adapter(UUID(int=747), "editor", "acp", None, "unknown", True, NOW)
    with pytest.raises(AgentMissing):
        await agents.refresh(BOB, LAPTOP, [agent], NOW)
    await agents.refresh(ALICE, LAPTOP, [agent], NOW)
    await agents.refresh(ALICE, LAPTOP, [replace(agent, id=UUID(int=7777))], NOW)
    assert await agents.installs(ALICE, LAPTOP) == [agent]
    assert await agents.installs(BOB, LAPTOP) == []
    session = AgentSession(UUID(int=748), agent.id, RUN_ID, 0, {"branch": "mantle/demo"}, NOW)
    with pytest.raises(AgentMissing):
        await agents.start(BOB, session)
    with pytest.raises(AgentMissing):
        await agents.start(ALICE, replace(session, lease_epoch=10))
    await agents.start(ALICE, session)
    with pytest.raises(AgentMissing):
        await agents.start(ALICE, session)
    assert await agents.sessions(ALICE, LAPTOP) == [session]
    assert not await agents.sessions(BOB, LAPTOP)
    result = replace(session, status="done", usage={"input_tokens": 17}, finished_at=NOW)
    with pytest.raises(AgentMissing):
        await agents.finish(BOB, result)
    await agents.finish(ALICE, result)
    with pytest.raises(AgentMissing):
        await agents.finish(ALICE, result)
    assert await agents.sessions(ALICE, LAPTOP) == [result]
    retry = replace(session, id=UUID(int=910))
    await agents.start(ALICE, retry)
    with pytest.raises(AgentMissing):
        await agents.start(ALICE, replace(session, id=UUID(int=911)))
    await agents.refresh(ALICE, LAPTOP, [], NOW + timedelta(seconds=1))
    await agents.refresh(ALICE, LAPTOP, [agent], NOW)
    latest = await agents.installs(ALICE, LAPTOP)
    assert len(latest) == 1 and not latest[0].available


async def test_a_run_holds_one_session_for_each_installed_agent(agents: AgentStore) -> None:
    first = Adapter(UUID(int=750), "claude", "acp", None, "ok", True, NOW)
    second = Adapter(UUID(int=751), "codex", "acp", None, "ok", True, NOW)
    await agents.refresh(ALICE, LAPTOP, [first, second], NOW)
    outer = AgentSession(UUID(int=752), first.id, RUN_ID, 0, {}, NOW)
    inner = AgentSession(UUID(int=753), second.id, RUN_ID, 0, {}, NOW)
    await agents.start(ALICE, outer)
    await agents.start(ALICE, inner)
    for used in (first, second):
        with pytest.raises(AgentMissing):
            await agents.start(ALICE, AgentSession(UUID(int=754), used.id, RUN_ID, 0, {}, NOW))
    await agents.finish(ALICE, replace(inner, status="done", finished_at=NOW))
    left = [s.id for s in await agents.sessions(ALICE, LAPTOP) if s.status == "running"]
    assert left == [outer.id]


@pytest.mark.integration
async def test_parent_transition_fences_unfinished_agent_session(access_db: Database) -> None:
    from test_device_access_store import TASK_ID

    from mantle.substrate.tasks_protocol import Transition

    tasks = await _running(PostgresDeviceAccessStore(access_db))
    assert tasks
    store = PostgresAgentStore(access_db)
    adapter = Adapter(UUID(int=720), "editor", "acp", None, "ok", True, NOW)
    await store.refresh(ALICE, LAPTOP, [adapter], NOW)
    session = AgentSession(UUID(int=721), adapter.id, RUN_ID, 0, {}, NOW)
    await store.start(ALICE, session)
    await tasks.transition(
        ALICE, TASK_ID, Transition("failed", error_code="agent_forbidden"), None, NOW
    )
    (closed,) = await store.sessions(ALICE, LAPTOP)
    assert closed.status == "cancelled" and closed.finished_at == NOW
    with pytest.raises(AgentMissing):
        await store.finish(ALICE, replace(session, status="done", finished_at=NOW))
