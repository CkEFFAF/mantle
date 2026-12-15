from pathlib import Path
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from mantle_device.files import OperationError
from mantle_device.relay import Relays, allowed, command, configure


async def test_only_local_aliases_can_start_a_fixed_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = AsyncMock()
    monkeypatch.setattr("asyncio.create_subprocess_exec", process)
    relays = Relays(tmp_path)
    key = UUID(int=37)
    target = UUID(int=444)
    args = {"alias": "worker", "link": str(key), "target": str(target)}
    with pytest.raises(OperationError):
        await relays.run("relay.open", args)
    for bad in ("-o", "x y", "a/b", "user@host", "a\n"):
        with pytest.raises(ValueError):
            configure(tmp_path, bad, 6123)
    configure(tmp_path, "worker", 6123, target)
    assert allowed(tmp_path) == {"worker": (6123, str(target))}
    assert await relays.run("relay.probe", args) == {"active": False}
    cmd = command("wss://gateway.example.test:9443/device/v4", "worker", 6123, key, target)
    assert "127.0.0.1:6123:gateway.example.test:9443" in cmd
    assert cmd[-9:] == [
        "mantle",
        "device",
        "run",
        "--via-port",
        "6123",
        "--expected-device",
        target.hex,
        "--via-link",
        key.hex,
    ]
    forwarded = command("wss://gateway.example.test/device/v4", "worker", 6123, key, target, 6543)
    assert "127.0.0.1:6123:127.0.0.1:6543" in forwarded
    with pytest.raises(OperationError):
        await relays.run("relay.open", {**args, "target": str(UUID(int=445))})
    await relays.run("relay.close", args)
    with pytest.raises(OperationError):
        await relays.run("relay.open", args)
    assert "BatchMode=yes" in cmd and "StrictHostKeyChecking=yes" in cmd
    configure(tmp_path, "worker", None)
    assert not allowed(tmp_path)
    with pytest.raises(OperationError):
        await relays.run("relay.open", args)
    process.assert_not_awaited()


async def test_concurrent_open_and_close_cannot_leave_a_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import Mock

    from mantle_device.storage import Configuration

    target, link = UUID(int=459), UUID(int=460)
    configure(tmp_path, "lab", 5533, target)
    monkeypatch.setattr(
        Configuration,
        "load",
        lambda self: SimpleNamespace(device_endpoint="wss://gateway.example.test/device/v4"),
    )
    process = Mock(returncode=None, wait=AsyncMock(return_value=0))
    launch = AsyncMock(return_value=process)
    monkeypatch.setattr("asyncio.create_subprocess_exec", launch)
    relays = Relays(tmp_path)
    args = {"link": str(link), "alias": "lab", "target": str(target)}
    try:
        await asyncio.gather(relays.run("relay.open", args), relays.run("relay.close", args))
        with pytest.raises(OperationError):
            await relays.run("relay.open", args)
        launch.assert_awaited_once()
        process.terminate.assert_called_once()
        assert not relays._active
    finally:
        await relays.close()
