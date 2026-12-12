"""Y protocol v1 messages on authenticated document channels."""

import asyncio
import base64
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from pycrdt import Decoder, create_update_message, read_message, write_message
from pydantic import BaseModel, ConfigDict, Field

from mantle.files.documents import MAX_STATE, Documents, difference
from mantle.substrate.library_protocol import Invalid, Missing

MAX_WIRE = 4 * ((MAX_STATE + 16) // 3)
type Frame = dict[str, object]


class DocumentMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    op: Literal["document"]
    ch: str = Field(max_length=45, pattern=r"^document:[0-9a-f-]{36}$")
    data: str = Field(min_length=4, max_length=MAX_WIRE)
    request: int = Field(ge=0, le=2147483647, default=0)


def identifier(channel: str) -> UUID:
    try:
        key = UUID(channel.removeprefix("document:"))
    except ValueError:
        raise Missing from None
    if channel != f"document:{key}":
        raise Missing
    return key


def encode(channel: str, seq: int, data: bytes) -> Frame:
    return {
        "ch": channel,
        "seq": seq,
        "type": "document.sync",
        "data": base64.b64encode(data).decode("ascii"),
    }


def decode(value: str) -> tuple[int, bytes]:
    try:
        raw = base64.b64decode(value, validate=True)
        if raw[0] == 1:
            kind = 3
            body = raw[1:]
        elif raw[0] == 0 and raw[1] in (0, 1, 2):
            kind = raw[1]
            body = raw[2:]
        else:
            raise Invalid
        # A bounded payload's canonical varuint length always fits in three bytes.
        if not any(byte < 128 for byte in body[:3]):
            raise Invalid
        payload = read_message(body)
        if not payload or len(payload) > MAX_STATE or body != write_message(payload):
            raise Invalid
        if kind == 3:
            # Only anonymous online status. No user-supplied markup or arbitrary metadata.
            if len(payload) > 64:
                raise Invalid
            reader = Decoder(payload)
            if (
                reader.read_var_uint() != 1
                or reader.read_var_uint() > 0xFFFFFFFF
                or reader.read_var_uint() > 0xFFFFFFFF
                or reader.read_var_string() not in ('{"active":true}', "null")
                or reader.length != 0
            ):
                raise Invalid
        return kind, payload
    except Exception:
        raise Invalid from None


@dataclass(frozen=True)
class Delivery:
    reply: Frame | None = None
    peers: Frame | None = None
    dirty: bool = False


class DocumentChannel:
    def __init__(self, service: Documents, slots: asyncio.Semaphore) -> None:
        self.service = service
        self.slots = slots

    async def allowed(self, channel: str) -> bool:
        try:
            key = identifier(channel)
            item = await self.service.lib.get(key)
            return item.provenance.get("ref") == channel
        except Missing:
            return False

    async def hello(self, channel: str) -> Frame:
        _, row = await self.service.get(identifier(channel))
        return encode(channel, row.seq, b"\x00\x00" + write_message(row.state_vector))

    async def receive(self, command: DocumentMessage) -> Delivery:
        channel = command.ch
        key = identifier(channel)
        kind, payload = decode(command.data)
        if kind == 3:
            await self.service.lib.get(key)
            return Delivery(peers=encode(channel, 0, b"\x01" + write_message(payload)))
        if kind == 0:
            _, row = await self.service.get(key)
            diff = await asyncio.to_thread(difference, row, payload)
            return Delivery(reply=encode(channel, row.seq, b"\x00\x01" + write_message(diff)))
        row, changed = await self.service.update(key, payload)
        return Delivery(
            reply={
                "type": "document.ack",
                "ch": channel,
                "seq": row.seq,
                "request": command.request,
            },
            peers=encode(channel, row.seq, create_update_message(payload)) if changed else None,
            dirty=row.seq > row.snapshot_seq,
        )

    async def close(self, channel: str) -> None:
        async with self.slots:
            await self.service.close(identifier(channel))
