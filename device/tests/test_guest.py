import asyncio
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from mantle_device import guest
from mantle_device.agents import sandbox
from mantle_device.connection import _invoke, _Wire
from mantle_device.files import OperationError
from mantle_device.operations import Operations
from mantle_protocol import InvokeFrame, InvokePayload, decode_frame

IMAGE = "local/guest@sha256:" + "5" * 64
KEY = str(UUID(int=873))
DATA = {"job_id": KEY, "input": "private text", "timeout_s": 8}


_inspect = guest._image_ok


@pytest.fixture(autouse=True)
def image_check(monkeypatch):
    monkeypatch.setattr(guest, "_image_ok", AsyncMock(return_value=True))


def process(output=b"processed"):
    result = Mock(returncode=0)
    result.wait = AsyncMock(return_value=0)
    result.communicate = AsyncMock(return_value=(b"", b""))
    result.stdout.read = AsyncMock(side_effect=[output, b""])
    return result


async def test_disabled_unpinned_or_missing_docker_never_runs_on_the_host(monkeypatch, tmp_path):
    create = AsyncMock()
    monkeypatch.setattr(guest.asyncio, "create_subprocess_exec", create)
    ops = Operations(tmp_path)
    for value, available in (("", True), ("local/guest:latest", True), (IMAGE, False)):
        monkeypatch.setenv("MANTLE_GUEST_IMAGE", value)
        monkeypatch.setattr(
            sandbox.shutil, "which", lambda _, ok=available: "docker" if ok else None
        )
        assert "guest.v1" not in ops.features()
        with pytest.raises(OperationError):
            await ops.run("guest.job", DATA, AsyncMock())
    create.assert_not_called()


async def test_only_owner_selected_image_runs_with_private_stdin_and_limited_output(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("MANTLE_GUEST_IMAGE", IMAGE)
    monkeypatch.setattr(sandbox.shutil, "which", lambda _: "docker")
    main = process()
    start = AsyncMock(side_effect=[process(), main, process()])
    monkeypatch.setattr(guest.asyncio, "create_subprocess_exec", start)
    ops = Operations(tmp_path)
    assert "guest.v1" in ops.features()
    for change in (
        {"image": "another"},
        {"command": "other"},
        {"env": {}},
        {"timeout_s": True},
        {"input": "a" * 16385},
        {"mount": "C:"},
    ):
        with pytest.raises(OperationError):
            await ops.run("guest.job", {**DATA, **change}, AsyncMock())
    start.assert_not_called()
    result = await ops.run("guest.job", DATA, AsyncMock())
    assert result == {"exit_code": 0, "output": "processed"}
    argv = start.await_args_list[0].args
    assert argv[:2] == ("docker", "create") and argv[-1] == IMAGE
    assert {
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pull=never",
        "--user=65534:65534",
        "--log-driver=none",
        "--cpus=1",
        "--memory=512m",
        "--pids-limit=64",
    } <= set(argv)
    assert all(
        not part.startswith(("--env", "--mount", "--volume", "--privileged", "--device"))
        for part in argv
    )
    assert "private" not in str(argv)
    main.stdin.write.assert_called_once_with(b"private text")
    main.stdin.close.assert_called_once()
    assert start.await_args_list[1].args == (
        "docker",
        "start",
        "--attach",
        "--interactive",
        argv[argv.index("--name") + 1],
    )
    assert start.await_args_list[2].args == (
        "docker",
        "rm",
        "--force",
        "--volumes",
        argv[argv.index("--name") + 1],
    )


async def test_output_overflow_still_cleans_up(monkeypatch):
    monkeypatch.setattr(guest, "image", lambda: IMAGE)
    start = AsyncMock(side_effect=[process(), process(b"x" * 32769), process()])
    monkeypatch.setattr(guest.asyncio, "create_subprocess_exec", start)
    with pytest.raises(OperationError):
        await guest.GuestJobs().run("guest.job", DATA)
    assert start.await_args_list[-1].args[:3] == ("docker", "rm", "--force")


async def test_grace_signal_can_only_reach_one_matching_job_and_cancellation_removes_it(
    monkeypatch,
):
    monkeypatch.setattr(guest, "image", lambda: IMAGE)
    running = asyncio.Event()
    main = process()
    main.returncode = None

    async def blocked(size):
        running.set()
        await asyncio.Event().wait()

    main.stdout.read = blocked
    start = AsyncMock(side_effect=[process(), main, process(), process()])
    monkeypatch.setattr(guest.asyncio, "create_subprocess_exec", start)
    jobs = guest.GuestJobs()
    active = asyncio.create_task(jobs.run("guest.job", DATA))
    try:
        await asyncio.wait_for(running.wait(), 2)
        with pytest.raises(OperationError):
            await jobs.run("guest.finish", {"job_id": str(UUID(int=77))})
        with pytest.raises(OperationError):
            await jobs.run("guest.job", DATA)
        assert await jobs.run("guest.finish", {"job_id": KEY}) == {"signalled": True}
    finally:
        active.cancel()
        await asyncio.gather(active, return_exceptions=True)
    main.kill.assert_called_once()
    assert start.await_args_list[2].args[:3] == ("docker", "kill", "--signal=TERM")
    assert start.await_args_list[-1].args[:3] == ("docker", "rm", "--force")
    assert start.await_args_list[2].args[-1] == start.await_args_list[-1].args[-1]
    assert jobs._running is None


async def test_unnegotiated_and_mismatched_wire_requests_are_refused():
    socket = AsyncMock()
    wire = _Wire(socket)
    ops = AsyncMock()
    for run, features in [(KEY, []), (str(UUID(int=123)), ["guest.v1"])]:
        wire.negotiated = frozenset(features)
        await _invoke(
            wire,
            ops,
            InvokeFrame(
                id=2, p=InvokePayload(op="guest.job", run_id=run, args=DATA, lease_epoch=0)
            ),
        )
        assert not decode_frame(socket.send.await_args.args[0]).p.ok
    ops.run.assert_not_called()


@pytest.mark.parametrize("cancel_at", ["create", "start"])
async def test_repeated_cancellation_does_not_skip_removal_or_release_slot(monkeypatch, cancel_at):
    monkeypatch.setattr(guest, "image", lambda: IMAGE)
    building = asyncio.Event()
    proceed = asyncio.Event()
    removing = asyncio.Event()
    removed = asyncio.Event()
    commands = []

    async def spawn(command, op, *args, **kwargs):
        commands.append(op)
        if op == cancel_at:
            building.set()
            await proceed.wait()
        elif op == "rm":
            removing.set()
            await removed.wait()
        return process()

    monkeypatch.setattr(guest.asyncio, "create_subprocess_exec", spawn)
    jobs = guest.GuestJobs()
    active = asyncio.create_task(jobs.run("guest.job", DATA))
    await asyncio.wait_for(building.wait(), 1)
    active.cancel()
    proceed.set()
    await asyncio.wait_for(removing.wait(), 1)
    active.cancel()
    await asyncio.sleep(0)
    assert not active.done()
    with pytest.raises(OperationError):
        await jobs.run("guest.job", DATA)
    removed.set()
    with pytest.raises(asyncio.CancelledError):
        await active
    assert commands == (["create", "rm"] if cancel_at == "create" else ["create", "start", "rm"])
    assert jobs._running is None


@pytest.mark.parametrize(
    "daemon_code,output,ok", [(0, b"", True), (1, b"", False), (0, b"still running", False)]
)
async def test_failed_removal_only_releases_slot_after_confirmed_absence(
    monkeypatch, daemon_code, output, ok
):
    monkeypatch.setattr(guest, "image", lambda: IMAGE)
    removal = process()
    removal.wait.return_value = 1
    query = process()
    query.returncode = daemon_code
    query.communicate.return_value = (output, b"")
    start = AsyncMock(side_effect=[process(), process(), removal, query])
    monkeypatch.setattr(guest.asyncio, "create_subprocess_exec", start)
    jobs = guest.GuestJobs()
    if ok:
        await jobs.run("guest.job", DATA)
        assert jobs._running is None
    else:
        with pytest.raises(OperationError):
            await jobs.run("guest.job", DATA)
        with pytest.raises(OperationError):
            await jobs.run("guest.job", DATA)
    assert start.await_count == 4 and start.await_args_list[-1].args[1:3] == ("container", "ls")


@pytest.mark.parametrize(
    "status,output,allowed", [(0, b"volumes\n", False), (1, b"none", False), (0, b"none\n", True)]
)
async def test_image_inspection_disallows_writable_volumes(monkeypatch, status, output, allowed):
    inspected = process()
    inspected.returncode = status
    inspected.communicate.return_value = (output, b"")
    spawn = AsyncMock(return_value=inspected)
    monkeypatch.setattr(guest.asyncio, "create_subprocess_exec", spawn)
    assert await _inspect(IMAGE) is allowed
    assert spawn.await_args.args[:3] == ("docker", "image", "inspect")
    assert spawn.await_args.args[-1] == IMAGE
    if not allowed:
        monkeypatch.setattr(guest, "image", lambda: IMAGE)
        monkeypatch.setattr(guest, "_image_ok", _inspect)
        with pytest.raises(OperationError):
            await guest.GuestJobs().run("guest.job", DATA)
        assert all(c.args[1] == "image" for c in spawn.await_args_list)
