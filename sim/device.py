import asyncio
import hmac
from contextlib import suppress
from itertools import count
from time import perf_counter, time
from typing import Annotated, Literal
from uuid import UUID

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from mantle_protocol import (
    VERSION,
    ChallengeFrame,
    CloseCode,
    Frame,
    HelloFrame,
    HelloPayload,
    InventoryFrame,
    PingFrame,
    PongFrame,
    ProofFrame,
    ProofPayload,
    ProtocolError,
    TimestampPayload,
    WelcomeFrame,
    WelcomePayload,
    decode_frame,
    encode_frame,
    inventory_digest,
    negotiate_version,
    proof_message,
)
from pydantic import BaseModel, Field, JsonValue, TypeAdapter, ValidationError
from websockets.asyncio.client import ClientConnection


class Connect(BaseModel):
    type: Literal["connect"] = "connect"
    version: Literal[4]
    device_id: str = Field(min_length=1)


class Heartbeat(BaseModel):
    type: Literal["heartbeat"] = "heartbeat"


class Inventory(BaseModel):
    type: Literal["inventory"] = "inventory"
    os: str = Field(min_length=1)
    capabilities: list[str]


DeviceFrame = Annotated[Connect | Heartbeat | Inventory, Field(discriminator="type")]
_FRAME = TypeAdapter[DeviceFrame](DeviceFrame)

app = FastAPI(title="Mantle device simulator")


@app.websocket("/device/v4")
async def device_link(socket: WebSocket) -> None:
    await socket.accept()
    device_id: str | None = None
    try:
        while True:
            message = await socket.receive()
            if message["type"] == "websocket.disconnect":
                return
            raw = message.get("bytes")
            if device_id is None and isinstance(raw, bytes):
                await _reference(socket, raw)
                return
            try:
                frame = _FRAME.validate_json(message.get("text") or "")
            except ValidationError:
                await socket.close(code=1008, reason="Invalid device frame")
                return

            if isinstance(frame, Connect) and device_id is None:
                device_id = frame.device_id
            elif isinstance(frame, Connect) or device_id is None:
                await socket.close(code=1008, reason="Send one connect frame first")
                return

            await socket.send_json({"type": "ack", "event": frame.type, "device_id": device_id})
    except WebSocketDisconnect:
        return


async def _reference(socket: WebSocket, raw: bytes) -> None:
    try:
        first = decode_frame(raw)
        if not isinstance(first, HelloFrame):
            raise ProtocolError(CloseCode.INVALID_FRAME, "Hello is required")
        server_ids = count(1)
        await socket.send_bytes(
            encode_frame(
                WelcomeFrame(
                    id=next(server_ids),
                    re=first.id,
                    p=WelcomePayload(
                        version=negotiate_version(first.p.versions),
                        features=[],
                        server_time=int(time() * 1000),
                    ),
                )
            )
        )
        previous_id = first.id
        inventory: dict[str, JsonValue] = {}
        while True:
            frame = decode_frame(await socket.receive_bytes())
            if frame.id <= previous_id:
                raise ProtocolError(CloseCode.INVALID_FRAME, "Frame identifier must increase")
            previous_id = frame.id
            if isinstance(frame, PingFrame):
                reply = PongFrame(id=next(server_ids), re=frame.id, p=frame.p)
                await socket.send_bytes(encode_frame(reply))
            elif isinstance(frame, InventoryFrame):
                report = frame.p
                updated: dict[str, JsonValue] = (
                    {}
                    if report.full
                    else {
                        name: section
                        for name, section in inventory.items()
                        if name not in report.excluded
                    }
                )
                for name, section in report.data.items():
                    updated[name] = section
                if not hmac.compare_digest(
                    inventory_digest(updated, report.excluded).hex(), report.hash
                ):
                    raise ProtocolError(CloseCode.INVALID_FRAME, "Inventory hash mismatch")
                inventory = updated
            elif not isinstance(frame, PongFrame):
                raise ProtocolError(CloseCode.INVALID_FRAME, "Unexpected device frame")
    except ProtocolError as error:
        await socket.close(code=int(error.close_code))
    except (KeyError, ValueError):
        await socket.close(code=int(CloseCode.INVALID_FRAME))


class SimulatedPeer:
    """A protocol client for benchmark-owned sockets and synthetic keys."""

    def __init__(self, socket: ClientConnection) -> None:
        self._socket = socket
        self._ids = count(1)
        self._reader: asyncio.Task[None] | None = None
        self._pings: dict[int, asyncio.Future[float]] = {}
        self._last = -1

    async def _get(self) -> Frame:
        raw = await self._socket.recv()
        if not isinstance(raw, bytes):
            raise ProtocolError(CloseCode.INVALID_FRAME, "Expected binary data")
        frame = decode_frame(raw)
        if frame.id <= self._last:
            raise ProtocolError(CloseCode.INVALID_FRAME, "Frame identifier must increase")
        self._last = frame.id
        return frame

    async def _send(self, frame: Frame) -> None:
        await self._socket.send(encode_frame(frame))

    async def start(self, device_id: UUID, signer: Ed25519PrivateKey) -> None:
        hello = HelloFrame(
            id=next(self._ids),
            p=HelloPayload(
                versions=[VERSION],
                features=[],
                client_version="0.1.0-sim",
                device_id=str(device_id),
            ),
        )
        await self._send(hello)
        first = await self._get()
        if isinstance(first, ChallengeFrame) and first.re == hello.id:
            signature = signer.sign(proof_message(first.p.nonce, device_id, first.p.server_time))
            await self._send(
                ProofFrame(
                    id=next(self._ids),
                    re=first.id,
                    p=ProofPayload(signature=signature),
                )
            )
            first = await self._get()
        if not isinstance(first, WelcomeFrame) or first.re != hello.id:
            raise ProtocolError(CloseCode.INVALID_IDENTITY, "Simulated device was not welcomed")
        self._reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        while True:
            frame = await self._get()
            if isinstance(frame, PingFrame):
                await self._send(PongFrame(id=next(self._ids), re=frame.id, p=frame.p))
            elif isinstance(frame, PongFrame) and frame.re is not None:
                if (future := self._pings.get(frame.re)) is not None and not future.done():
                    future.set_result(perf_counter())
            else:
                raise ProtocolError(
                    CloseCode.INVALID_FRAME, "Unexpected frame in benchmark session"
                )

    async def heartbeat(self) -> float:
        if self._reader is None:
            raise RuntimeError("The simulated device has not started")
        if self._reader.done():
            await self._reader
        ticket = next(self._ids)
        future: asyncio.Future[float] = asyncio.get_running_loop().create_future()
        self._pings[ticket] = future
        start = perf_counter()
        try:
            await self._send(PingFrame(id=ticket, p=TimestampPayload(ts=int(time() * 1000))))
            async with asyncio.timeout(10):
                return ((await future) - start) * 1000
        finally:
            del self._pings[ticket]

    async def close(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
            with suppress(asyncio.CancelledError):
                await self._reader
