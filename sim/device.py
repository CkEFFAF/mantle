import asyncio
import hmac
from collections.abc import Awaitable, Callable
from contextlib import suppress
from itertools import count
from time import perf_counter, time
from typing import Annotated, Literal
from uuid import UUID

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from mantle_protocol import (
    VERSION,
    CallFrame,
    CallPayload,
    CallResultFrame,
    CallResultPayload,
    ChallengeFrame,
    CloseCode,
    Frame,
    HelloFrame,
    HelloPayload,
    InventoryFrame,
    InvokeFrame,
    InvokePayload,
    LogFrame,
    LogPayload,
    PingFrame,
    PongFrame,
    ProofFrame,
    ProofPayload,
    ProtocolError,
    ResultFrame,
    ResultPayload,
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


type InvokeHandler = Callable[[InvokePayload], Awaitable[tuple[list[str], ResultPayload]]]
"""Answer an invocation with log lines and a result."""


class SimulatedPeer:
    """A protocol client for benchmark-owned sockets and synthetic keys."""

    def __init__(
        self,
        socket: ClientConnection,
        *,
        features: tuple[str, ...] = (),
        on_invoke: InvokeHandler | None = None,
    ) -> None:
        self._socket = socket
        self._ids = count(1)
        self._reader: asyncio.Task[None] | None = None
        self._pings: dict[int, asyncio.Future[float]] = {}
        self._last = -1
        self._features = list(features)
        self._on_invoke = on_invoke
        self._sending = asyncio.Lock()
        self._jobs: set[asyncio.Task[None]] = set()
        self._calls: dict[int, asyncio.Future[CallResultPayload]] = {}
        self.invokes: list[InvokePayload] = []
        self.invoke_ids: list[int] = []
        self.granted: frozenset[str] = frozenset()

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
        async with self._sending:
            numbered = frame if frame.id else frame.model_copy(update={"id": next(self._ids)})
            await self._socket.send(encode_frame(numbered))

    async def start(self, device_id: UUID, signer: Ed25519PrivateKey) -> None:
        hello = HelloFrame(
            id=next(self._ids),
            p=HelloPayload(
                versions=[VERSION],
                features=self._features,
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
        self.granted = frozenset(first.p.features)
        self._reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        while True:
            frame = await self._get()
            if isinstance(frame, PingFrame):
                await self._send(PongFrame(id=next(self._ids), re=frame.id, p=frame.p))
            elif isinstance(frame, PongFrame) and frame.re is not None:
                if (future := self._pings.get(frame.re)) is not None and not future.done():
                    future.set_result(perf_counter())
            elif isinstance(frame, CallResultFrame):
                if (answer := self._calls.get(frame.re)) is not None and not answer.done():
                    answer.set_result(frame.p)
            elif isinstance(frame, InvokeFrame) and self._on_invoke is not None:
                self.invokes.append(frame.p)
                self.invoke_ids.append(frame.id)
                job = asyncio.create_task(self._answer(frame))
                self._jobs.add(job)
                job.add_done_callback(self._jobs.discard)
            else:
                raise ProtocolError(
                    CloseCode.INVALID_FRAME, "Unexpected frame in benchmark session"
                )

    async def _answer(self, frame: InvokeFrame) -> None:
        assert self._on_invoke is not None
        logs, result = await self._on_invoke(frame.p)
        for line in logs:
            payload = LogPayload(ts=int(time() * 1000), level="info", message=line)
            await self._send(LogFrame(id=0, re=frame.id, p=payload))
        await self._send(ResultFrame(id=0, re=frame.id, p=result))

    async def call(
        self, invoke_id: int, tool: str, args: dict[str, JsonValue]
    ) -> CallResultPayload:
        """Make a tool call for a running invocation and wait for the gateway's answer."""
        ticket = next(self._ids)
        answer: asyncio.Future[CallResultPayload] = asyncio.get_running_loop().create_future()
        self._calls[ticket] = answer
        try:
            await self._send(
                CallFrame(id=ticket, re=invoke_id, p=CallPayload(tool=tool, args=args))
            )
            async with asyncio.timeout(10):
                return await answer
        finally:
            del self._calls[ticket]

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
