"""Non-interactive local agents and POSIX terminal output without a shell."""

import asyncio
import json
import os
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from ..admin import without
from ..files import OperationError
from ..quiet import NO_WINDOW

type Emit = Callable[[str, str], Awaitable[None]]


def usage(raw: object) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    valid = {}
    for name, aliases in {
        "input_tokens": ("input_tokens", "inputTokens"),
        "output_tokens": ("output_tokens", "outputTokens"),
        "cached_tokens": ("cached_tokens", "cachedInputTokens"),
        "cost_micros": ("cost_micros",),
    }.items():
        for alias in aliases:
            number = raw.get(alias)
            if type(number) is int and 0 <= number < 2**53:
                valid[name] = number
                break
    return valid


async def run(
    command: list[str],
    root: Path,
    prompt: str,
    emit: Emit,
    timeout: float,
    *,
    terminal: bool,
    stop: Callable[[asyncio.subprocess.Process], Awaitable[None]],
) -> dict[str, Any]:
    master = slave = None
    if terminal:
        if sys.platform == "win32":
            raise OperationError("forbidden", "This terminal adapter requires POSIX")
        master, slave = os.openpty()
    try:
        process = await asyncio.create_subprocess_exec(
            *await asyncio.to_thread(without, command),
            cwd=root,
            stdin=asyncio.subprocess.PIPE,
            stdout=slave if slave is not None else asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=sys.platform != "win32",
            limit=1024 * 1024,
            creationflags=NO_WINDOW,
        )
    except BaseException:
        if master is not None:
            os.close(master)
        raise
    finally:
        if slave is not None:
            os.close(slave)
    transport = None
    try:
        reader = process.stdout
        if master is not None:
            reader = asyncio.StreamReader(limit=1024 * 1024)
            transport, _ = await asyncio.get_running_loop().connect_read_pipe(
                lambda: asyncio.StreamReaderProtocol(reader), os.fdopen(master, "rb", buffering=0)
            )
        assert process.stdin and reader
        process.stdin.write((prompt + "\n").encode())
        process.stdin.close()
        text = ""
        counters: dict[str, int] = {}
        async with asyncio.timeout(timeout):
            while True:
                try:
                    line = await reader.readline()
                except OSError as error:
                    if terminal and error.errno == 5:
                        break
                    raise
                if not line:
                    break
                message = line.decode("utf8", "replace")
                if not terminal and message.lstrip().startswith("{"):
                    try:
                        obj = json.loads(message)
                    except ValueError:
                        obj = None
                    if isinstance(obj, dict):
                        counters.update(usage(obj.get("usage")))
                        part = obj.get("text", obj.get("result"))
                        if not isinstance(part, str):
                            continue
                        message = part
                text = (text + message)[-65536:]
                for offset in range(0, len(message), 512):
                    await emit(
                        "info",
                        json.dumps(
                            {"acp": "text", "text": message[offset : offset + 512]},
                            ensure_ascii=False,
                        ),
                    )
            if await process.wait() != 0:
                raise OperationError("state_conflict", "Local agent failed")
        return {"text": text, "usage": counters, "stop_reason": "end_turn"}
    except TimeoutError:
        raise OperationError("timeout", "Agent did not finish") from None
    except ValueError:
        raise OperationError("validation_failed", "Invalid agent output") from None
    finally:
        if transport:
            transport.close()
        if process.returncode is None:
            await stop(process)
