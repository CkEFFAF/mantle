import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from mantle_protocol import ResultPayload

from mantle.core.errors import MantleError
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.fabric import guest
from mantle.fabric.links import DeviceUnavailable
from mantle.substrate.shares_protocol import SharedGrant

NOW = datetime(2026, 1, 1, tzinfo=UTC)
ACTOR = TenantContext(UUID(int=84))
DEVICE = UUID(int=88)
JOB = UUID(int=89)
SHARE = SharedGrant(
    UUID(int=81),
    DEVICE,
    UUID(int=83),
    ACTOR.user_id,
    UUID(int=86),
    {"exec": True, "device.view": True},
    "active",
    NOW,
    NOW,
    None,
    None,
    5,
)


def runner():
    store = Mock(grants=AsyncMock(return_value=[SHARE]), guest_job=AsyncMock(return_value=True))
    store.shared_devices = AsyncMock(return_value=[Mock(id=DEVICE, owner_id=SHARE.owner_id)])
    links = Mock(online=Mock(return_value={"guest.v1"}), invoke=AsyncMock())
    clock = FakeClock(NOW)
    service = guest.GuestRunner(store, links, clock, lambda: JOB)
    return service, store, links, clock


@pytest.mark.parametrize(
    "why", ["disconnect", "expired", "narrower", "revoked", "other_grant", "suspended", "no_grant"]
)
async def test_no_release_when_access_ends_during_job(why, monkeypatch):
    monkeypatch.setattr(guest, "POLL_SECONDS", 0.005)
    service, store, links, clock = runner()
    stopped = asyncio.Event()
    browser = AsyncMock(return_value=False)

    async def invoke(*args, **kwargs):
        try:
            if why == "disconnect":
                browser.return_value = True
            elif why == "expired":
                store.grants.return_value = [replace(SHARE, ends_at=NOW)]
            elif why == "narrower":
                store.grants.return_value = [replace(SHARE, permissions={"device.view": True})]
            elif why == "revoked":
                store.grants.return_value = [replace(SHARE, revoked_at=NOW, grace_seconds=0)]
            elif why == "suspended":
                store.shared_devices.return_value = []
            elif why == "other_grant":
                store.grants.return_value = [replace(SHARE, id=UUID(int=82))]
            else:
                store.grants.return_value = []
            await asyncio.Event().wait()
        finally:
            stopped.set()

    links.invoke.side_effect = invoke
    with pytest.raises(MantleError):
        await asyncio.wait_for(service.run(ACTOR, DEVICE, "secret", 10, browser), 1)
    assert stopped.is_set() and links.invoke.await_count == 1
    assert [c.args[4] for c in store.guest_job.await_args_list] == ["started", "cancelled"]


@pytest.mark.parametrize("why", ["offline", "too_big", "bad_shape", "transport", "race"])
async def test_no_guest_fallback_or_remote_diagnostics(why):
    service, store, links, clock = runner()
    if why == "offline":
        links.online.return_value = {"invoke.v1"}
    elif why == "too_big":
        links.invoke.return_value = ResultPayload(
            ok=True, data={"exit_code": 0, "output": "国" * 11000}
        )
    elif why == "bad_shape":
        links.invoke.return_value = ResultPayload(
            ok=True, data={"exit_code": 0, "output": "hidden", "env": "private"}
        )
    elif why == "race":
        links.invoke.return_value = ResultPayload(
            ok=True, data={"exit_code": 0, "output": "private"}
        )
        store.guest_job.side_effect = [True, False, True]
    else:
        links.invoke.side_effect = DeviceUnavailable("private")
    with pytest.raises(MantleError) as denied:
        await service.run(ACTOR, DEVICE, "secret", 10, AsyncMock(return_value=False))
    assert "private" not in str(denied.value)
    if why == "offline":
        store.guest_job.assert_not_called()
        links.invoke.assert_not_called()
    else:
        assert links.invoke.await_count == 1
        assert store.guest_job.await_args_list[-1].args[4] == (
            "cancelled" if why == "race" else "failed"
        )


async def test_rejected_grace_signal_cancels_promptly(monkeypatch):
    monkeypatch.setattr(guest, "POLL_SECONDS", 0.005)
    service, store, links, clock = runner()
    cancelled = asyncio.Event()

    async def invoke(owner, device, op, args, **kwargs):
        if op == "guest.finish":
            return ResultPayload(ok=True, data={"signalled": False})
        store.grants.return_value = [replace(SHARE, revoked_at=NOW, grace_seconds=600)]
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    links.invoke.side_effect = invoke
    with pytest.raises(MantleError):
        await asyncio.wait_for(
            service.run(ACTOR, DEVICE, "data", 200, AsyncMock(return_value=False)), 1
        )
    assert cancelled.is_set() and links.invoke.await_count == 2
