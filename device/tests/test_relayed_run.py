"""A client started through an SSH relay must not outlive its channel or block the next one."""

import asyncio
import os
import signal
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from mantle_device import connection
from mantle_device.errors import AlreadyRunning
from mantle_device.storage import Configuration

pytestmark = pytest.mark.skipif(os.name == "nt", reason="sshd process semantics")


def _program(directory: Path) -> str:
    return textwrap.dedent(
        f"""
        import asyncio, sys
        from pathlib import Path
        from uuid import UUID
        from mantle_device import connection
        from mantle_device.storage import Configuration

        async def serve(*args):
            async with connection._only_client(Configuration(Path({str(directory)!r})), True):
                Path({str(directory / "pid")!r}).write_text(str(__import__("os").getpid()))
                await asyncio.sleep(60)

        connection._run = serve
        asyncio.run(connection.run_device(None, via_port=16443, via_link=UUID(int=1)))
        """
    )


async def _until(check, seconds: float = 15) -> bool:
    for _ in range(int(seconds * 10)):
        if check():
            return True
        await asyncio.sleep(0.1)
    return False


async def test_relayed_client_leaves_when_its_output_is_closed(tmp_path: Path):
    tmp_path.chmod(0o700)
    client = subprocess.Popen(
        [sys.executable, "-c", _program(tmp_path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
    )
    try:
        assert await _until((tmp_path / "pid").exists)
        assert client.poll() is None and client.stdout
        client.stdout.close()
        assert await _until(lambda: client.poll() is not None)
        assert client.returncode == 0
        with Configuration(tmp_path).running():
            pass
    finally:
        client.kill()
        client.wait()


async def test_relayed_client_leaves_when_its_parent_is_gone(tmp_path: Path):
    tmp_path.chmod(0o700)
    with (tmp_path / "output").open("w") as output:
        parent = subprocess.Popen(
            ["/bin/sh", "-c", '"$0" -c "$1" & wait', sys.executable, _program(tmp_path)],
            stdin=subprocess.DEVNULL,
            stdout=output,
        )
    try:
        assert await _until((tmp_path / "pid").exists)
        pid = int((tmp_path / "pid").read_text())
    finally:
        parent.kill()
        parent.wait()

    def released() -> bool:
        try:
            with Configuration(tmp_path).running():
                return True
        except AlreadyRunning:
            return False

    try:
        assert await _until(released)
    finally:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


async def test_only_a_relayed_client_waits_for_the_one_before(tmp_path: Path, monkeypatch):
    tmp_path.chmod(0o700)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(connection.asyncio, "sleep", lambda _: real_sleep(0))
    config, entered = Configuration(tmp_path), asyncio.Event()

    async def take():
        async with connection._only_client(config, True):
            entered.set()

    with config.running():
        with pytest.raises(AlreadyRunning):
            async with connection._only_client(config, False):
                pass
        waiting = asyncio.create_task(take())
        for _ in range(5):
            await real_sleep(0)
        assert not entered.is_set() and not waiting.done()
    await waiting
    assert entered.is_set()
