import base64
from hashlib import sha256
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from mantle_protocol import ResultPayload

from mantle.core.errors import MantleError
from mantle.core.tenancy import TenantContext
from mantle.fabric.links import DeviceUnavailable
from mantle.gateway.routes.agents import _fetch_patch


@pytest.mark.parametrize(
    "mode",
    [
        "reconnected",
        "missing",
        "transport",
        "oversize",
        "bad_offset",
        "bad_encoding",
        "short",
        "corrupt",
        "ok",
    ],
)
async def test_verified_patch_disallows_partial_and_replaced_replies(mode):
    data = b"private text"
    reply = {"offset": 0, "size": len(data), "data": base64.b64encode(data).decode("ascii")}
    client = Mock()
    client.online.return_value = frozenset({"agent.patch.v1", "agents.v1"})
    client.connection.return_value = UUID(int=7)
    if mode == "reconnected":
        client.connection.side_effect = [UUID(int=7), UUID(int=7), UUID(int=8)]
    if mode == "missing":
        client.online.return_value = frozenset({"agents.v1"})
    if mode == "oversize":
        reply["size"] = 8 * 1024 * 1024 + 1
    if mode == "bad_offset":
        reply["offset"] = 2
    if mode == "bad_encoding":
        reply["data"] = "??"
    if mode == "short":
        reply["size"] = len(data) + 1
    if mode == "corrupt":
        reply["data"] = base64.b64encode(b"!" * len(data)).decode()
    client.invoke = AsyncMock(return_value=ResultPayload(ok=True, data=reply))
    if mode == "transport":
        client.invoke.side_effect = DeviceUnavailable("private text")
    request = _fetch_patch(
        client, TenantContext(UUID(int=1)), UUID(int=2), UUID(int=3), sha256(data).hexdigest()
    )
    if mode == "ok":
        assert await request == data
    else:
        with pytest.raises(MantleError) as problem:
            await request
        assert "private text" not in str(problem.value)
        if mode == "missing":
            client.invoke.assert_not_called()


async def test_patch_slot_is_per_device_and_released_on_cancellation():
    import asyncio

    client = Mock()
    client.online.return_value = frozenset({"agent.patch.v1", "agents.v1"})
    client.connection.return_value = UUID(int=7)
    started = asyncio.Event()
    ctx = TenantContext(UUID(int=1))
    digest = sha256(b"x").hexdigest()
    response = ResultPayload(ok=True, data={"size": 1, "offset": 0, "data": "eA=="})

    async def wait_for_cancel(*args, **kwargs):
        started.set()
        await asyncio.Event().wait()

    client.invoke = AsyncMock(side_effect=wait_for_cancel)
    device = UUID(int=2)
    pending = asyncio.create_task(_fetch_patch(client, ctx, device, UUID(int=3), digest))
    try:
        await asyncio.wait_for(started.wait(), 2)
        client.invoke = AsyncMock(return_value=response)
        with pytest.raises(MantleError) as error:
            await _fetch_patch(client, ctx, device, UUID(int=4), digest)
        assert error.value.status_code == 409
        client.invoke.assert_not_awaited()
        assert await _fetch_patch(client, ctx, UUID(int=5), UUID(int=6), digest) == b"x"
    finally:
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
    assert await _fetch_patch(client, ctx, device, UUID(int=4), digest) == b"x"
