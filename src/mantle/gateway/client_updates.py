"""Hand the signed device client release to connected devices that run an older one (m15 §4)."""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

from mantle.core.protocol import Clock, IdSource
from mantle.fabric.links import DeviceLinks, DeviceUnavailable
from mantle.substrate.devices_protocol import Device

_LOG = logging.getLogger("mantle.device_updates")
UPDATE_FEATURE = "client.update.v1"
_FILE = "client.json"
_MAX_FILE = 980_000
_AGAIN = timedelta(hours=1)
_STATUS_S, _SEND_S = 15, 150


def version_key(version: object) -> tuple[int, ...]:
    if not isinstance(version, str):
        return ()
    numbers = version.split(".")
    if not 2 <= len(numbers) <= 4 or not all(n.isascii() and n.isdigit() for n in numbers):
        return ()
    return tuple(int(n) for n in numbers)


class ClientRelease(BaseModel):
    """What ``device/release.py`` wrote. The device checks the signature, not this server."""

    model_config = ConfigDict(extra="ignore", frozen=True)
    version: str
    manifest: str
    signature: str
    wheels: tuple[str, ...]

    def args(self) -> dict[str, JsonValue]:
        value: dict[str, JsonValue] = self.model_dump(mode="json")
        return value


def load_release(folder: Path | None) -> ClientRelease | None:
    if folder is None:
        return None
    path = folder / _FILE
    try:
        if path.stat().st_size > _MAX_FILE:
            raise ValueError
        release = ClientRelease.model_validate(json.loads(path.read_text("utf-8")))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, ValidationError):
        _LOG.warning("The device client release could not be read")
        return None
    return release if version_key(release.version) else None


class FailedUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")
    version: str = ""
    reason: Literal["crashed", "not_connected", "needs"] = "crashed"
    needs: str | None = None


class ClientStatus(BaseModel):
    """What the device says about its own client."""

    model_config = ConfigDict(extra="ignore")
    version: str
    auto: bool = True
    waiting: str | None = None
    failed: FailedUpdate | None = None


@dataclass(slots=True)
class _Seen:
    connection: UUID
    at: datetime


class UpdateRefused(Exception):
    """The device answered but did not take the release."""


class ClientUpdates:
    def __init__(
        self, links: DeviceLinks, clock: Clock, ids: IdSource, release: ClientRelease | None
    ) -> None:
        self.links, self._clock, self._ids = links, clock, ids
        self.release = release
        self._seen: dict[UUID, _Seen] = {}
        self._work: asyncio.Task[None] | None = None

    def able(self, owner: UUID, device: UUID) -> bool:
        return UPDATE_FEATURE in (self.links.online(owner, device) or ())

    def newer(self, version: str) -> bool:
        return self.release is not None and version_key(self.release.version) > version_key(version)

    async def _call(
        self, owner: UUID, device: UUID, op: str, args: dict[str, JsonValue], seconds: float
    ) -> ClientStatus:
        reply = await self.links.invoke(
            owner, device, op, args, run_id=self._ids(), timeout_s=seconds
        )
        if not reply.ok:
            raise UpdateRefused
        try:
            return ClientStatus.model_validate(reply.data)
        except ValidationError:
            raise UpdateRefused from None

    async def status(self, owner: UUID, device: UUID, *, auto: bool | None = None) -> ClientStatus:
        args: dict[str, JsonValue] = {} if auto is None else {"auto": auto}
        return await self._call(owner, device, "client.status", args, _STATUS_S)

    async def send(self, owner: UUID, device: UUID, *, asked: bool) -> ClientStatus:
        """Send the release. The device installs it and changes over when nothing runs there."""
        if self.release is None:
            raise UpdateRefused
        args = {**self.release.args(), "asked": asked}
        return await self._call(owner, device, "client.update", args, _SEND_S)

    def _relaying(self, owner: UUID, device: UUID) -> bool:
        """Someone works on a device behind a jump host; which host it is does not matter."""
        return any(d.busy and d.owner == owner and d.target != device for d in self.links.routed())

    async def _offer(self, owner: UUID, device: UUID) -> None:
        try:
            state = await self.status(owner, device)
            if not state.auto or state.waiting or not self.newer(state.version):
                return
            await self.send(owner, device, asked=False)
            _LOG.info("Device %s takes the new client", device)
        except (DeviceUnavailable, TimeoutError, UpdateRefused):
            _LOG.info("Device %s did not take the new client", device)

    async def _round(self, devices: list[tuple[UUID, UUID]]) -> None:
        for owner, device in devices:
            await self._offer(owner, device)

    async def tick(self, find: Callable[[UUID, UUID], Awaitable[Device | None]]) -> None:
        """Offer the release to each device once per connection, and now and then after that."""
        if self.release is None or (self._work and not self._work.done()):
            return
        now, due = self._clock.now(), []
        online = set()
        for owner, device, features in self.links.connected():
            online.add(device)
            connection = self.links.connection(owner, device)
            if UPDATE_FEATURE not in features or connection is None:
                continue
            seen = self._seen.get(device)
            if seen and seen.connection == connection and now - seen.at < _AGAIN:
                continue
            row = await find(owner, device)
            if row is None or row.revoked_at is not None or self._relaying(owner, device):
                continue
            self._seen[device] = _Seen(connection, now)
            due.append((owner, device))
        self._seen = {k: v for k, v in self._seen.items() if k in online}
        if due:
            # One after another: a bad release shows on the first device, and links stay free.
            self._work = asyncio.create_task(self._round(due))

    async def close(self) -> None:
        if self._work is not None:
            self._work.cancel()
            await asyncio.gather(self._work, return_exceptions=True)
