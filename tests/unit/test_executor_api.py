"""0011 executor defaults and validation do not alter placement or infer paid fallback."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from pydantic import ValidationError

from mantle.core.errors import MantleError
from mantle.core.executor import to_executor, to_runtime
from mantle.core.tenancy import TenantContext
from mantle.gateway.routes.bots import AcpRuntime, LocalAgentExecutor, UpdateBot, _execution

ME = TenantContext(UUID(int=7))
DEVICE = UUID(int=9)
LOCAL = {"kind": "local_agent", "agent": "codex", "device_id": str(DEVICE), "cwd": "/lab"}


def test_round_trip_wait_and_explicit_paid_fallback():
    legacy = {**LOCAL, "kind": "acp"}
    assert to_executor(legacy) == {**LOCAL, "fallback": "wait"}
    assert to_runtime(LOCAL) == legacy
    assert "fallback" not in legacy
    paid = {**LOCAL, "fallback": "native"}
    assert to_executor(to_runtime(paid)) == paid
    assert to_runtime({"kind": "native", "profile": "chat"}) == {"kind": "native"}
    with pytest.raises(ValueError):
        to_executor({"kind": "unknown"})
    for invalid in (
        dict(LOCAL, fallback="auto"),
        dict(LOCAL, token="private"),
        dict(LOCAL, kind="acp"),
    ):
        with pytest.raises(ValidationError):
            UpdateBot.model_validate({"version": 1, "executor": invalid})


def test_a_new_choice_of_agent_uses_the_built_in_model_while_its_device_is_away():
    assert LocalAgentExecutor.model_validate(LOCAL).fallback == "native"
    assert LocalAgentExecutor.model_validate({**LOCAL, "fallback": "wait"}).fallback == "wait"


async def test_owned_device_required_even_if_shared_and_legacy_inputs_default_to_wait():
    device = SimpleNamespace(owner_id=ME.user_id, revoked_at=None)
    registry = SimpleNamespace(get=AsyncMock(return_value=device))
    found = SimpleNamespace(devices=registry)
    local = LocalAgentExecutor.model_validate(dict(LOCAL, cwd="/lab/./", fallback="wait"))
    old = AcpRuntime.model_validate(dict(LOCAL, kind="acp"))
    assert (
        (await _execution(ME, found, local))
        == (await _execution(ME, found, old))
        == dict(LOCAL, kind="acp")
    )
    chosen = LocalAgentExecutor.model_validate(LOCAL)
    assert await _execution(ME, found, chosen) == dict(LOCAL, kind="acp", fallback="native")
    device.owner_id = UUID(int=777)
    with pytest.raises(MantleError) as denied:
        await _execution(ME, found, local)
    assert denied.value.status_code == 404
    device.owner_id = ME.user_id
    device.revoked_at = 1
    with pytest.raises(MantleError) as revoked:
        await _execution(ME, found, old)
    assert revoked.value.status_code == 404
