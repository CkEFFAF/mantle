"""The end of what a background command writes, wherever it writes it (0011 §4.6, 0023 §3)."""

import base64
import binascii
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import IdSource
from mantle.core.tenancy import TenantContext
from mantle.fabric.links import DeviceLinks, DeviceUnavailable
from mantle.runtime.epochs import log_of
from mantle.substrate.background_protocol import BackgroundCommand
from mantle.substrate.device_access_protocol import DeviceAccessStore, InvalidPath, normal_path

_TAIL = 16_000


class LogReader:
    """A log the command writes itself is opened with its bot's own right to read there."""

    def __init__(self, links: DeviceLinks, access: DeviceAccessStore, ids: IdSource) -> None:
        self._links, self._access, self._ids = links, access, ids

    async def tail(self, ctx: TenantContext, row: BackgroundCommand) -> str | None:
        """``None`` when the device does not answer."""
        path = row.log_path or log_of(row.command, row.cwd)
        text = await self._file(ctx, row, path) if path else ""
        if text:
            return text
        found = await self._ask(ctx, row.device_id, "background.look", {"id": str(row.id)})
        said = found.get("log_tail") if found is not None else None
        return said if isinstance(said, str) else None

    async def gpus(
        self, ctx: TenantContext, row: BackgroundCommand
    ) -> tuple[tuple[int, ...], str | None]:
        """Which GPUs its processes are on, and their model. Nothing from an older client."""
        found = await self._ask(
            ctx, row.device_id, "background.look", {"id": str(row.id), "gpus": True}
        )
        cards = found.get("gpus") if found is not None else None
        seen = {
            index: str(card.get("name") or "")
            for card in (cards if isinstance(cards, list) else [])[:64]
            if isinstance(card, dict)
            and isinstance(index := card.get("index"), int)
            and 0 <= index < 1000
        }
        names = " / ".join(dict.fromkeys(name for _, name in sorted(seen.items()) if name))
        return tuple(sorted(seen)), names[:120].replace("\x00", "") or None

    async def _ask(
        self, ctx: TenantContext, device: UUID, op: str, args: dict[str, JsonValue]
    ) -> dict[str, JsonValue] | None:
        try:
            reply = await self._links.invoke(
                ctx.user_id, device, op, args, run_id=self._ids(), timeout_s=20
            )
        except (DeviceUnavailable, TimeoutError):
            return None
        return reply.data if reply.ok and isinstance(reply.data, dict) else None

    async def _file(self, ctx: TenantContext, row: BackgroundCommand, raw: str) -> str:
        try:
            path = normal_path(raw)
        except InvalidPath:
            return ""
        root = await self._access.use(
            ctx, row.device_id, "files.read", path, row.bot_id, consume=False
        )
        if root is None:
            return ""
        place: dict[str, JsonValue] = {"path": path, "allowed_root": root}
        first = await self._ask(ctx, row.device_id, "files.read", {**place, "length": 0})
        size = first.get("size") if first else None
        if not isinstance(size, int):
            return ""
        part = await self._ask(
            ctx,
            row.device_id,
            "files.read",
            {**place, "offset": max(0, size - _TAIL), "length": _TAIL},
        )
        try:
            data = base64.b64decode(str(part.get("data") or "") if part else "")
        except binascii.Error:
            return ""
        return data.decode("utf-8", "replace").replace("\x00", "\ufffd")
