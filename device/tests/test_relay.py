import asyncio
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


def _output(data: bytes):
    stream = asyncio.StreamReader()
    stream.feed_data(data)
    stream.feed_eof()
    return stream


def _checked(extra: bytes = b""):
    from unittest.mock import Mock

    return Mock(
        returncode=0,
        wait=AsyncMock(return_value=0),
        stdout=_output(b"hostname lab.example.test\ncontrolmaster false\ntunnel false\n" + extra),
    )


@pytest.mark.parametrize("end", ["expire", "disallow", "remove", "bind"])
async def test_short_enrollment_permit_is_bound_to_local_alias_link_and_registration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, end: str
):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from mantle_device import relay
    from mantle_device.storage import Configuration

    device, link, target = UUID(int=900), UUID(int=901), UUID(int=902)
    local = SimpleNamespace(
        server="https://gw.example.test:9443",
        device_id=device,
        device_endpoint="wss://devices.example.test:8443/device/v4",
    )
    monkeypatch.setattr(Configuration, "load", lambda self: local)
    clock = Mock(return_value=1000)
    monkeypatch.setattr(relay, "time", clock)
    process = Mock(returncode=None, wait=AsyncMock(return_value=0))
    normal = Mock(returncode=None, wait=AsyncMock(return_value=0))
    process.stderr = _output(b"Allocated port 16443 for remote forward to gw.example.test:9443\r\n")
    launch = AsyncMock(side_effect=[_checked(), process, normal])
    monkeypatch.setattr("asyncio.create_subprocess_exec", launch)
    relays = Relays(tmp_path)
    args = {"link": str(link), "alias": "gpu2"}
    with pytest.raises(OperationError):
        await relays.run("relay.enroll", args)
    for alias in ("-bad", "alice@host", "gpu 2"):
        with pytest.raises(ValueError):
            relay.prepare(tmp_path, alias, link)
    relay.prepare(tmp_path, "gpu2", link)
    try:
        for bad in (
            {"alias": "another"},
            {"link": str(target)},
            {"token": "sensitive"},
            {"port": 4422},
            {"target": str(device)},
        ):
            with pytest.raises(OperationError):
                await relays.run("relay.enroll", {**args, **bad})
        local.device_id = target
        with pytest.raises(OperationError):
            await relays.run("relay.enroll", args)
        local.device_id = device
        relays.upstream = 6443
        with pytest.raises(OperationError):
            await relays.run("relay.enroll", args)
        relays.upstream = None
        with pytest.raises(OperationError):
            await relays.run("relay.open", {**args, "target": str(target)})
        launch.assert_not_called()
        assert await relays.run("relay.enroll", args) == {"port": 16443}
        assert await relays.run("relay.enroll", args) == {"port": 16443}
        assert launch.await_count == 2
        assert launch.await_args_list[0].args[1] == "-G"
        argv = launch.await_args.args
        assert argv[-4:] == ("-N", "-R", "127.0.0.1:0:gw.example.test:9443", "gpu2")
        assert "StrictHostKeyChecking=yes" in argv and "ControlPath=none" in argv
        assert "ForkAfterAuthentication=no" in argv and "ControlPersist=no" in argv
        assert not any(part in argv for part in ("mantle", str(link), str(device), "--token"))
        if end == "expire":
            clock.return_value = 1900
        elif end == "disallow":
            configure(tmp_path, "gpu2", None)
        elif end == "remove":
            await relays.run("relay.close", args)
        else:
            configure(tmp_path, "gpu2", 16443, target)
            assert (await relays.run("relay.open", {**args, "target": str(target)}))["active"]
            assert launch.await_args.args[-3:] == (target.hex, "--via-link", link.hex)
        with pytest.raises(OperationError):
            await relays.run("relay.enroll", args)
        process.terminate.assert_called_once()
    finally:
        await relays.close()


@pytest.mark.parametrize(
    "unsafe",
    [
        b"localforward 6401 [localhost]:8000",
        b"remoteforward 6402 [localhost]:8001",
        b"dynamicforward 6403",
        b"forkafterauthentication yes",
        b"controlpersist 300",
        b"tunnel ethernet",
        b"clearallforwardings yes",
    ],
)
async def test_enrollment_rejects_inherited_ssh_forwarding_or_background_mode(unsafe, monkeypatch):
    from mantle_device.relay import _check_alias

    launch = AsyncMock(return_value=_checked(unsafe + b"\n"))
    monkeypatch.setattr("asyncio.create_subprocess_exec", launch)
    with pytest.raises(OperationError, match="alias"):
        await _check_alias("gpu2")
    assert launch.await_args.args[:2] == ("ssh", "-G")


@pytest.mark.parametrize(
    "result", ["exited", "denied", "wrong", "privileged", "cancel", "withdraw"]
)
async def test_enrollment_does_not_report_an_unconfirmed_ssh_forward(tmp_path, monkeypatch, result):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from mantle_device import relay
    from mantle_device.storage import Configuration

    local = SimpleNamespace(server="https://gw.example.test", device_id=UUID(int=30))
    monkeypatch.setattr(Configuration, "load", lambda self: local)
    link = UUID(int=33)
    relay.prepare(tmp_path, "lab", link)
    stream = asyncio.StreamReader()
    entered = asyncio.Event()
    process = Mock(returncode=None, wait=AsyncMock(return_value=0), stderr=stream)
    process.terminate.side_effect = stream.feed_eof

    async def launch(*argv, **kwargs):
        if argv[1] == "-G":
            return _checked()
        entered.set()
        return process

    monkeypatch.setattr("asyncio.create_subprocess_exec", launch)
    relays = Relays(tmp_path)
    request = asyncio.create_task(relays.run("relay.enroll", {"link": str(link), "alias": "lab"}))
    await asyncio.wait_for(entered.wait(), 1)
    assert not request.done()
    if result == "cancel":
        request.cancel()
    else:
        if result == "withdraw":
            configure(tmp_path, "lab", None)
        if result == "exited":
            process.returncode = 1
        stream.feed_data(
            {
                "denied": b"forwarding failed confidential stderr\n",
                "wrong": b"Allocated port 16443 for remote forward to other.example.test:443\n",
                "privileged": b"Allocated port 443 for remote forward to gw.example.test:443\n",
            }.get(result, b"Allocated port 16143 for remote forward to gw.example.test:443\n")
        )
        stream.feed_eof()
    with pytest.raises(asyncio.CancelledError if result == "cancel" else OperationError) as error:
        await asyncio.wait_for(request, 2)
    assert "confidential" not in str(error.value)
    if result != "exited":
        process.terminate.assert_called_once()
    assert not relays._active


async def test_enrollment_forward_requires_both_features_on_device_wire(tmp_path):
    from mantle_device.connection import _invoke, _Wire
    from mantle_device.operations import Operations
    from mantle_protocol import InvokeFrame, InvokePayload, ResultFrame, decode_frame

    ops = Operations(tmp_path)
    invoke = AsyncMock(return_value={"port": 13210})
    socket = AsyncMock()
    wire = _Wire(socket)
    frame = InvokeFrame(
        id=1,
        p=InvokePayload(
            op="relay.enroll",
            args={"alias": "gpu2", "link": str(UUID(int=8))},
            run_id=str(UUID(int=5)),
            lease_epoch=0,
        ),
    )
    from unittest.mock import patch

    with patch.object(Relays, "run", invoke):
        for features in ({"relay.v1"}, {"relay.enroll.v1"}, set(ops.features())):
            wire.negotiated = frozenset(features)
            await _invoke(wire, ops, frame)
            response = decode_frame(socket.send.await_args.args[0])
            assert isinstance(response, ResultFrame)
            assert response.p.ok == (len(features) > 1)
    invoke.assert_awaited_once()
