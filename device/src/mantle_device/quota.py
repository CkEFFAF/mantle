"""How much of its plan a local agent has used, asked over ACP ``quota/status``.

No prompt is sent, so reading costs nothing, and the agent's own sign-in stays with the agent.
"""

import asyncio
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from pydantic import JsonValue

from .acp import MAX_LINE, PROTOCOL_VERSION, AgentError, _agent_environment, _Client, stop_agent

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


async def read_quota(command: list[str], *, timeout: float = QUOTA_WAIT_S) -> JsonObject:
    """``supported`` is false for an agent that does not report a quota."""
    if shutil.which(command[0]) is None:
        raise AgentError("not_found", "The agent is not installed on this device")

    def nowhere(_: object) -> Path:
        raise AgentError("forbidden", "Reading the quota opens no files")

    async def quiet(_level: str, _text: str) -> None: ...

    with tempfile.TemporaryDirectory(prefix="mantle-quota-", ignore_cleanup_errors=True) as empty:
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=empty,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=MAX_LINE,
            env=_agent_environment(True, None),
            start_new_session=sys.platform != "win32",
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
                if not isinstance(able, dict) or "quota" not in able:
                    return {"supported": False, "pools": []}
                pools = _pools(await client.request("quota/status", {}))
                if not pools:
                    # Some agents can only ask through an open session.
                    await client.request("session/new", {"cwd": empty, "mcpServers": []})
                    pools = _pools(await client.request("quota/status", {}))
                return {"supported": True, "pools": [*pools]}
        except TimeoutError:
            raise AgentError("timeout", "The agent did not report its quota in time") from None
        finally:
            await stop_agent(process, reader)
