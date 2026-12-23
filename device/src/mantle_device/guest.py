"""Short, guest-only batch jobs. Nothing from the owner is mounted into the image."""

import asyncio
import os
import secrets
from contextlib import suppress
from uuid import UUID

from .agents.sandbox import supported
from .features import GUEST_IMAGE_ENV
from .files import OperationError
from .quiet import NO_WINDOW

MAX_INPUT = 16384
MAX_OUTPUT = 32768
MAX_TIME = 300


def image() -> str | None:
    selected = os.environ.get(GUEST_IMAGE_ENV, "")
    return selected if selected and supported([selected]) else None


def _argv(selected: str, name: str) -> list[str]:
    return [
        "docker",
        "create",
        "--rm",
        "--interactive",
        "--pull=never",
        "--name",
        name,
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user=65534:65534",
        "--pids-limit=64",
        "--memory=512m",
        "--cpus=1",
        "--tmpfs=/tmp:rw,nosuid,nodev,noexec,size=32m",
        "--workdir=/tmp",
        "--log-driver=none",
        selected,
    ]


async def _control(*args: str) -> bool:
    process = await asyncio.create_subprocess_exec(
        "docker",
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        creationflags=NO_WINDOW,
    )
    try:
        return await asyncio.wait_for(process.wait(), 5) == 0
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()


async def _communicate(process: asyncio.subprocess.Process, data: bytes) -> tuple[int, str]:
    # Bound stdout while feeding stdin. Never put guest data on a command line
    # or include daemon diagnostics in the guest's reply.
    assert process.stdin is not None and process.stdout is not None
    process.stdin.write(data)
    process.stdin.close()
    content = bytearray()
    while chunk := await process.stdout.read(4096):
        content.extend(chunk)
        if len(content) > MAX_OUTPUT:
            raise OperationError("validation_failed", "Guest output exceeded its limit")
    return await process.wait(), bytes(content).decode("utf-8", errors="replace")


async def _image_ok(selected: str) -> bool:
    # A Dockerfile VOLUME would create a writable anonymous volume even with
    # --read-only. Inspect the same immutable digest used in docker create.
    check = await asyncio.create_subprocess_exec(
        "docker",
        "image",
        "inspect",
        "--format={{if .Config.Volumes}}volumes{{else}}none{{end}}",
        selected,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        creationflags=NO_WINDOW,
    )
    try:
        output, _ = await asyncio.wait_for(check.communicate(), 5)
        return check.returncode == 0 and output.strip() == b"none"
    finally:
        if check.returncode is None:
            with suppress(ProcessLookupError):
                check.kill()
            await check.wait()


async def _absent(name: str) -> bool:
    # --rm often removes a completed job before explicit removal. Daemon
    # unavailability must not be confused with a successful empty listing.
    check = await asyncio.create_subprocess_exec(
        "docker",
        "container",
        "ls",
        "--all",
        "--quiet",
        "--filter",
        "name=^/" + name + "$",
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        creationflags=NO_WINDOW,
    )
    try:
        output, _ = await asyncio.wait_for(check.communicate(), 5)
        return check.returncode == 0 and not output.strip()
    finally:
        if check.returncode is None:
            with suppress(ProcessLookupError):
                check.kill()
            await check.wait()


class GuestJobs:
    def __init__(self) -> None:
        self._running: tuple[UUID, str] | None = None

    async def run(self, op: str, args: dict[str, object]) -> dict[str, object]:
        try:
            key = UUID(str(args.get("job_id")))
        except ValueError:
            raise OperationError("validation_failed", "Expected a guest job id") from None
        if op == "guest.finish" and set(args) == {"job_id"}:
            if not self._running or self._running[0] != key:
                raise OperationError("not_found", "No matching guest job")
            return {"signalled": await _control("kill", "--signal=TERM", self._running[1])}
        selected = image()
        if not selected:
            raise OperationError("forbidden", "Guest jobs are disabled")
        text = args.get("input")
        seconds = args.get("timeout_s")
        if (
            op != "guest.job"
            or set(args) != {"job_id", "input", "timeout_s"}
            or not isinstance(text, str)
            or len(text.encode("utf-8")) > MAX_INPUT
            or type(seconds) is not int
            or not 1 <= seconds <= MAX_TIME
        ):
            raise OperationError("validation_failed", "Invalid guest job")
        if self._running:
            raise OperationError("state_conflict", "This guest sandbox is busy")
        if not await _image_ok(selected):
            raise OperationError(
                "forbidden", "Guest image is unavailable or declares a writable volume"
            )
        if self._running:
            raise OperationError("state_conflict", "This guest sandbox is busy")
        name = "mantle-guest-" + secrets.token_hex(16)
        self._running = (key, name)
        # The daemon must finish creation before it is allowed to execute. A
        # cancelled create never proceeds to start, even if the CLI replies late.
        prepare = asyncio.create_task(_control(*_argv(selected, name)[1:]))
        starting: asyncio.Task[asyncio.subprocess.Process] | None = None
        try:
            async with asyncio.timeout(seconds):
                if not await asyncio.shield(prepare):
                    raise OperationError("state_conflict", "Unable to prepare the guest image")
                starting = asyncio.create_task(
                    asyncio.create_subprocess_exec(
                        "docker",
                        "start",
                        "--attach",
                        "--interactive",
                        name,
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL,
                        creationflags=NO_WINDOW,
                    )
                )
                process = await asyncio.shield(starting)
                code, output = await _communicate(process, text.encode("utf-8"))
            if code in (125, 126, 127):
                raise OperationError("state_conflict", "Unable to start the guest image")
            return {"exit_code": code, "output": output}
        except TimeoutError:
            raise OperationError("timeout", "Guest job timed out") from None
        finally:
            # invoke.cancel may be followed by another cancellation on socket
            # shutdown. Keep ownership until the independent reaper has finished.
            cleanup = asyncio.create_task(self._reap(name, prepare, starting))
            cancelled = False
            while not cleanup.done():
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    cancelled = True
            cleanup.result()
            if cancelled:
                raise asyncio.CancelledError

    async def _reap(
        self,
        name: str,
        prepare: asyncio.Task[bool],
        starting: asyncio.Task[asyncio.subprocess.Process] | None,
    ) -> None:
        await asyncio.gather(prepare, return_exceptions=True)
        process = None
        if starting is not None:
            await asyncio.gather(starting, return_exceptions=True)
            if not starting.cancelled() and starting.exception() is None:
                process = starting.result()
                if process.returncode is None:
                    with suppress(ProcessLookupError):
                        process.kill()
        try:
            removed = await _control("rm", "--force", "--volumes", name)
            if not removed and not await _absent(name):
                raise OperationError(
                    "state_conflict", "Guest sandbox cleanup could not be confirmed"
                )
            self._running = None
        finally:
            if process is not None and process.returncode is None:
                # Drain buffered stdout after killing the CLI to avoid a full
                # pipe blocking wait() during output-limit cleanup.
                with suppress(
                    TimeoutError, ProcessLookupError, BrokenPipeError, ConnectionResetError
                ):
                    await asyncio.wait_for(process.communicate(), 5)
