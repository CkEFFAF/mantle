"""How much of its plan a local agent has used, asked over ACP ``quota/status``.

No prompt is sent, so reading costs nothing, and the agent's own sign-in stays with the agent.
"""

import asyncio
import sys
import tempfile
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import JsonValue

from .acp import (
    MAX_LINE,
    PROTOCOL_VERSION,
    AgentError,
    _agent_environment,
    _Client,
    agent_command,
    stop_agent,
)
from .quiet import NO_WINDOW

type JsonObject = dict[str, JsonValue]
QUOTA_WAIT_S = 40.0
_METER_FIELDS = ("meterId", "label", "window", "resetsAt", "status", "unit")
_NUMBERS = ("usedPercent", "used", "limit")


def _pools(reply: Any) -> list[JsonObject]:
    """Keep the documented fields only; an agent may add account details of its own."""
    found: list[JsonObject] = []
    raw = reply.get("pools") if isinstance(reply, dict) else None
    for pool in raw if isinstance(raw, list) else []:
        if not isinstance(pool, dict):
            continue
        meters: list[JsonValue] = []
        listed = pool.get("meters")
        for meter in listed if isinstance(listed, list) else []:
            if not isinstance(meter, dict):
                continue
            row: JsonObject = {
                k: v[:80] for k in _METER_FIELDS if isinstance(v := meter.get(k), str)
            }
            row |= {
                k: v
                for k in _NUMBERS
                if isinstance(v := meter.get(k), int | float) and not isinstance(v, bool)
            }
            meters.append(row)
        found.append(
            {
                "id": str(pool.get("poolId", ""))[:80],
                "label": str(pool.get("label", ""))[:80],
                "state": str(pool.get("state", ""))[:20],
                "meters": meters[:16],
            }
        )
    return found[:16]


@dataclass(frozen=True, slots=True)
class Asked:
    client: _Client
    folder: str
    able: JsonObject


@asynccontextmanager
async def asking(
    command: list[str], timeout: float, late: str, folder: Path | None = None
) -> AsyncGenerator[Asked]:
    """Start an agent only to ask about itself: no prompt, no files and, unless told, no folder."""
    resolved = agent_command(command)
    if resolved is None:
        raise AgentError("not_found", "The agent is not installed on this device")

    def nowhere(_: object) -> Path:
        raise AgentError("forbidden", "Asking the agent about itself opens no files")

    async def quiet(_level: str, _text: str) -> None: ...

    with tempfile.TemporaryDirectory(prefix="mantle-quota-", ignore_cleanup_errors=True) as empty:
        at = str(folder or empty)
        process = await asyncio.create_subprocess_exec(
            *resolved,
            cwd=at,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=MAX_LINE,
            env=_agent_environment(True, None),
            start_new_session=sys.platform != "win32",
            creationflags=NO_WINDOW,
        )
        client = _Client(process, nowhere, quiet, duty=True)
        reader = asyncio.create_task(client.read())
        try:
            async with asyncio.timeout(timeout):
                started = await client.request(
                    "initialize",
                    {
                        "protocolVersion": PROTOCOL_VERSION,
                        "clientCapabilities": {
                            "fs": {"readTextFile": False, "writeTextFile": False},
                            "terminal": False,
                        },
                        "clientInfo": {"name": "mantle", "title": "Mantle", "version": "0.1.0"},
                    },
                )
                able = started.get("agentCapabilities") if isinstance(started, dict) else None
                yield Asked(client, at, able if isinstance(able, dict) else {})
        except TimeoutError:
            raise AgentError("timeout", late) from None
        finally:
            await stop_agent(process, reader)


async def where_it_starts[T](folders: list[Path], ask: Callable[[Path | None], Awaitable[T]]) -> T:
    """A command the owner wrote may only work from their own folders, so an agent that leaves
    at once in an empty one is asked again there."""
    for folder in (None, *folders):
        try:
            return await ask(folder)
        except AgentError as error:
            if error.code != "agent_exited" or folder == (folders[-1] if folders else None):
                raise
    raise AssertionError("unreachable")


async def read_quota(
    command: list[str], *, timeout: float = QUOTA_WAIT_S, folder: Path | None = None
) -> JsonObject:
    """``supported`` is false for an agent that does not report a quota."""
    late = "The agent did not report its quota in time"
    async with asking(command, timeout, late, folder) as agent:
        if "quota" not in agent.able:
            return {"supported": False, "pools": []}
        pools = _pools(await agent.client.request("quota/status", {}))
        if not pools:
            # Some agents can only ask through an open session.
            await agent.client.request("session/new", {"cwd": agent.folder, "mcpServers": []})
            pools = _pools(await agent.client.request("quota/status", {}))
        return {"supported": True, "pools": [*pools]}
