"""Plan creation must preserve other work and spaces owned by the learner."""

from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from fastapi import Request
from pydantic import SecretBytes

from mantle.core.errors import MantleError
from mantle.core.fakes import FakeClock
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext
from mantle.gateway.routes import learning_plans as plans
from mantle.gateway.routes.duties import Duties
from mantle.learning.duties import PLAN
from mantle.substrate.auth_fakes import InMemoryAuthStore
from mantle.substrate.duties_fakes import InMemoryDutyStore
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_protocol import Space

ME = TenantContext(UUID(int=1))
A, B, PHYSICS, BIOLOGY = (UUID(int=i) for i in range(2, 6))


@pytest.fixture
async def api(monkeypatch: pytest.MonkeyPatch) -> Any:
    clock = FakeClock()
    ids = iter(range(100, 200))
    db = Mock()
    db.unit_of_work.side_effect = lambda ctx: nullcontext()
    service = Duties(db, clock, lambda: UUID(int=next(ids)))
    tasks = InMemoryDutyStore({ME.user_id: {A, B}})
    spaces = InMemoryLearningStore()
    for key, title in ((PHYSICS, "Physics"), (BIOLOGY, "Biology")):
        await spaces.save_space(ME, Space(key, title), clock.now() - timedelta(days=30))

    async def bot(ctx: TenantContext, key: UUID) -> Any:
        return SimpleNamespace(
            id=key,
            status="active",
            runtime={"kind": "native"},
            scope_id=f"user:{ctx.user_id}/domain:learning",
        )

    monkeypatch.setattr(service, "tasks", tasks)
    monkeypatch.setattr(service.bots, "get", bot)
    monkeypatch.setattr(service.learning.library, "web", spaces)
    monkeypatch.setattr(plans, "services", AsyncMock(return_value=service))
    auth = InMemoryAuthStore()
    monkeypatch.setattr(plans, "PostgresAuthStore", lambda db: auth)
    keys = KeyRing(SecretBytes(bytes(range(32))), {})
    state = SimpleNamespace(secrets=SimpleNamespace(token_hmac_key=keys))
    request = Request({"type": "http", "app": SimpleNamespace(state=state)})
    return SimpleNamespace(
        tasks=tasks,
        spaces=spaces,
        now=clock.now(),
        args=(request, SimpleNamespace(tenant=lambda: ME)),
    )


async def test_plan_change_cannot_revoke_another_spaces_lease(api: Any) -> None:
    first = await plans.ask_for_plan(
        plans.PlanBody(space_id=PHYSICS, bot_id=A, topic="Physics"), *api.args
    )
    lease = UUID(int=42)
    await api.tasks.claim(ME, first.id, lease, api.now)
    with pytest.raises(MantleError) as conflict:
        await plans.ask_for_plan(
            plans.PlanBody(space_id=BIOLOGY, bot_id=B, topic="Biology"), *api.args
        )
    assert conflict.value.status_code == 409
    assert conflict.value.details == {"reason": "plan_in_progress"}
    assert (await api.tasks.assignments(ME))[PLAN] == A
    assert (await api.tasks.get(ME, first.id)).lease_id == lease
    second = await plans.ask_for_plan(
        plans.PlanBody(space_id=BIOLOGY, bot_id=A, topic="Biology"), *api.args
    )
    await api.tasks.assign(ME, PLAN, B, api.now)
    for key in (first.id, second.id):
        assert (await api.tasks.get(ME, key)).status == "cancelled"


async def test_stopping_a_plan_keeps_a_matching_empty_space(api: Any) -> None:
    task = await plans.ask_for_plan(
        plans.PlanBody(space_id=BIOLOGY, bot_id=B, topic="Biology"), *api.args
    )
    await plans.drop_plan(task.id, *api.args)
    assert {s.id for s in await api.spaces.spaces(ME)} == {BIOLOGY, PHYSICS}


async def test_only_clean_up_a_space_created_by_this_plan(api: Any) -> None:
    first = await plans.ask_for_plan(plans.PlanBody(bot_id=A, topic="Biology"), *api.args)
    assert first.space_id != BIOLOGY
    with pytest.raises(MantleError):
        await plans.ask_for_plan(plans.PlanBody(bot_id=B, topic="Physics"), *api.args)
    assert {s.id for s in await api.spaces.spaces(ME)} == {BIOLOGY, PHYSICS, first.space_id}
    for _ in range(2):
        await plans.drop_plan(first.id, *api.args)
    assert {s.id for s in await api.spaces.spaces(ME)} == {BIOLOGY, PHYSICS}
    second = await plans.ask_for_plan(plans.PlanBody(bot_id=B, topic="Physics"), *api.args)
    assert second.bot_id == B
    await api.spaces.save_space(ME, Space(second.space_id, "My Physics"), api.now, expected=1)
    await plans.drop_plan(second.id, *api.args)
    assert second.space_id in {s.id for s in await api.spaces.spaces(ME)}
