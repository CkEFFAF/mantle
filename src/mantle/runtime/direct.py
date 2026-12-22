"""Ask two devices to move a file between themselves, without the bytes passing here (m23 §4).

The target listens first; if the source cannot reach it (a Windows firewall, one-way routing),
the source listens instead. Receipts of staged chunks arrive as log lines from the receiver, so
progress stays durable and an interrupted copy can continue directly or through the gateway.
"""

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from pydantic import JsonValue

from mantle.core.tenancy import TenantContext

from .protocol import DeviceBridge, DeviceOffline, InvokeOutcome

DIRECT = "transfer.direct.v1"
DIRECT_MAX_BYTES = 64 * 1024 * 1024 * 1024
DIRECT_MIN_BYTES = 4 * 1024 * 1024
"""Below this, agreeing on a connection costs more than relaying the bytes."""
_OPEN_TIMEOUT_S = 15.0
_SLOWEST = 256 * 1024
"""Bytes per second below which a direct copy is given up."""
_GRACE_S = 30.0

type Route = Literal["direct_lan", "direct_overlay"]
type Received = Callable[[list[str]], Awaitable[None]]


class DirectBroken(Exception):
    """The devices found each other, or one of them refused, and the copy did not finish.

    The caller retries or relays the rest; a real refusal then surfaces with its own reason.
    """


@dataclass(frozen=True, slots=True)
class Copy:
    source: UUID
    source_args: dict[str, JsonValue]
    target: UUID
    target_args: dict[str, JsonValue]
    chunk: int
    size: int
    run_id: UUID


async def send_direct(
    bridge: DeviceBridge,
    ctx: TenantContext,
    copy: Copy,
    *,
    offset: int,
    received: Received,
    on_route: Callable[[Route], Awaitable[None]],
) -> bool:
    """True once every byte is staged on the target; False if neither side can reach the other."""
    for serving in ("receive", "send"):
        if await _attempt(bridge, ctx, copy, serving, offset, received, on_route):
            return True
    return False


async def _attempt(
    bridge: DeviceBridge,
    ctx: TenantContext,
    copy: Copy,
    serving: str,
    offset: int,
    received: Received,
    on_route: Callable[[Route], Awaitable[None]],
) -> bool:
    server = copy.target if serving == "receive" else copy.source
    client = copy.source if serving == "receive" else copy.target
    try:
        opened = await bridge.invoke(
            ctx, server, "transfer.open", {}, run_id=copy.run_id, timeout_s=_OPEN_TIMEOUT_S
        )
    except (DeviceOffline, TimeoutError):
        raise DirectBroken from None
    endpoint = opened.data if opened.ok and isinstance(opened.data, dict) else {}
    peers = endpoint.get("peers")
    if not isinstance(peers, list) or not peers or not isinstance(endpoint.get("ticket"), str):
        return False
    lines: asyncio.Queue[str | None] = asyncio.Queue()
    timeout_s = 120 + (copy.size - offset) / _SLOWEST
    reached = False
    done = offset

    async def ask(device: UUID, op: str, role: str, **extra: JsonValue) -> InvokeOutcome:
        async def note(_level: str, message: str) -> None:
            lines.put_nowait(message)

        args = copy.target_args if role == "receive" else copy.source_args
        try:
            return await bridge.invoke(
                ctx,
                device,
                op,
                {**args, "role": role, "offset": offset, "size": copy.size, **extra},
                run_id=copy.run_id,
                timeout_s=timeout_s,
                on_log=note,
            )
        except (DeviceOffline, TimeoutError):
            return InvokeOutcome(False, None, "device_unavailable")

    async def follow() -> None:
        nonlocal reached, done
        while (message := await lines.get()) is not None:
            entry = _line(message)
            if (route := entry.get("route")) in ("lan", "overlay"):
                reached = True
                await on_route("direct_overlay" if route == "overlay" else "direct_lan")
            elif hashes := _receipt(entry, done, copy):
                await received(hashes)
                done = min(copy.size, done + len(hashes) * copy.chunk)

    serve = asyncio.create_task(ask(server, "transfer.serve", serving, ticket=endpoint["ticket"]))
    dial = asyncio.create_task(
        ask(
            client,
            "transfer.dial",
            "send" if serving == "receive" else "receive",
            peers=peers,
            token=endpoint.get("token"),
            fingerprint=endpoint.get("fingerprint"),
        )
    )
    receipts = asyncio.create_task(follow())
    try:
        # ``receipts`` ends early only by raising, for example when the owner paused the copy.
        await asyncio.wait((dial, receipts), return_when=asyncio.FIRST_COMPLETED)
        if not receipts.done():
            finished = _status(dial.result()) == "done"
            # After a break the listener still reports what reached its disk. If nobody could
            # connect it would only wait out its window.
            grace = _GRACE_S if finished or reached else 0
            await asyncio.wait(
                (serve, receipts), timeout=grace, return_when=asyncio.FIRST_COMPLETED
            )
            lines.put_nowait(None)
        await receipts
    finally:
        for task in (serve, dial, receipts):
            task.cancel()
        await asyncio.gather(serve, dial, receipts, return_exceptions=True)
    if done == copy.size:
        return True
    if reached or not dial.result().ok:
        raise DirectBroken
    return False


def _status(outcome: InvokeOutcome) -> object:
    return outcome.data.get("status") if isinstance(outcome.data, dict) else None


def _line(message: str) -> dict[str, JsonValue]:
    try:
        entry = json.loads(message)
    except ValueError:
        return {}
    return entry if isinstance(entry, dict) else {}


def _receipt(entry: dict[str, JsonValue], done: int, copy: Copy) -> list[str]:
    hashes = entry.get("sha256")
    if not isinstance(hashes, list) or entry.get("offset") != done:
        return []
    left = (copy.size - done + copy.chunk - 1) // copy.chunk
    if len(hashes) > left:
        return []
    found = [h for h in hashes if isinstance(h, str) and re.fullmatch("[0-9a-f]{64}", h)]
    return found if len(found) == len(hashes) else []
