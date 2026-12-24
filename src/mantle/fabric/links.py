"""Authenticate registered devices and own the lifetime of their protocol sessions."""

import asyncio
import secrets
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import count
from time import monotonic, perf_counter
from typing import Literal, Protocol
from uuid import UUID

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from mantle_protocol import (
    CallFrame,
    CallResultFrame,
    CallResultPayload,
    ChallengeFrame,
    ChallengePayload,
    CloseCode,
    EmptyPayload,
    ErrorCode,
    ErrorFrame,
    ErrorPayload,
    Frame,
    HelloFrame,
    InventoryFrame,
    InvokeFrame,
    InvokePayload,
    LogFrame,
    OutboxAck,
    OutboxAckFrame,
    OutboxBatch,
    OutboxBatchFrame,
    PingFrame,
    PongFrame,
    ProgressFrame,
    ProofFrame,
    ProtocolError,
    RenewCSRFrame,
    RenewedFrame,
    RenewedPayload,
    RenewFrame,
    ResultFrame,
    ResultPayload,
    RevokedFrame,
    TimestampPayload,
    WelcomeFrame,
    WelcomePayload,
    decode_frame,
    encode_frame,
    negotiate_version,
    proof_message,
)
from pydantic import JsonValue

from mantle.core.device_pki import (
    CERTIFICATE_LIFETIME,
    CertificateError,
    CertificateIdentity,
    DeviceAuthority,
)
from mantle.core.protocol import Clock, IdSource
from mantle.substrate.devices_protocol import DeviceIdentity, DeviceLink, DeviceLinkStore

from .inventory import apply_report

_HANDSHAKE_TIMEOUT = 10
_RECONNECT_LIMIT = 8
_RECONNECT_WINDOW = 60
_RECONNECT_TRACKED = 4096
_TOUCH_EVERY = 10.0
INVOKE_FEATURE = "invoke.v1"
CALL_FEATURE = "call.v1"
BRIEF_FEATURE = "brief.v1"
CANCEL_OP = "invoke.cancel"
AGENT_CANCEL_WAIT_S = 8.0
"""How long a cancelled agent turn may take to end. Its session is opened again right after."""
MAX_CALLS = 8
"""Tool calls a device may have in flight at once."""

type CallHandler = Callable[
    [UUID, UUID, UUID, int, str, dict[str, JsonValue]], Awaitable[CallResultPayload]
]
"""(owner, device, run, lease epoch, tool, arguments) → result, for calls made during a running invoke."""


class DeviceUnavailable(Exception):
    """The device is offline, belongs to someone else, or does not support the operation."""


@dataclass(frozen=True, slots=True)
class InvokeEvent:
    kind: Literal["progress", "log"]
    message: str | None
    percent: float | None = None
    level: str | None = None


type InvokeListener = Callable[[InvokeEvent], Awaitable[None]]


@dataclass(slots=True)
class _Pending:
    result: "asyncio.Future[ResultPayload]"
    listener: InvokeListener | None
    run_id: UUID
    agent_epoch: int | None
    calls: set[asyncio.Task[None]] = field(default_factory=set)

    def stop_calls(self) -> None:
        self.agent_epoch = None
        for task in self.calls:
            if not task.cancelling():
                task.cancel()


async def _quietly(work: Awaitable[None]) -> None:
    try:
        await work
    except Exception:  # noqa: BLE001 - a hook must not break device sessions.
        return


class SocketClosed(Exception):
    """The peer closed the transport."""


class DeviceSocket(Protocol):
    async def recv(self) -> str | bytes: ...

    async def send(self, data: bytes) -> None: ...

    async def close(self, code: int) -> None: ...


class _Wire:
    def __init__(self, socket: DeviceSocket) -> None:
        self.socket = socket
        self.next_id = count(1).__next__
        self._received_id = -1
        self._sending = asyncio.Lock()
        self._closed = False

    async def receive(self, seconds: int) -> Frame:
        async with asyncio.timeout(seconds):
            raw = await self.socket.recv()
        if not isinstance(raw, bytes):
            raise ProtocolError(CloseCode.INVALID_FRAME, "Binary frames are required")
        frame = decode_frame(raw)
        if frame.id <= self._received_id:
            raise ProtocolError(CloseCode.INVALID_FRAME, "Frame identifiers must increase")
        self._received_id = frame.id
        return frame

    async def send(
        self,
        frame: Frame,
        *,
        on_id: Callable[[int], None] | None = None,
        before_send: Callable[[], Awaitable[None]] | None = None,
    ) -> int:
        """Number the frame as it is sent, so identifiers always increase on the wire.

        ``on_id`` runs before the bytes leave, so a reply cannot outrun its bookkeeping.
        """
        async with self._sending:
            if self._closed:
                raise SocketClosed
            if before_send is not None:
                await before_send()
            number = self.next_id()
            numbered = frame.model_copy(update={"id": number})
            if on_id is not None:
                on_id(number)
            await self.socket.send(encode_frame(numbered))
            return number

    async def close(self, code: CloseCode, *, revoked: bool = False) -> None:
        async with self._sending:
            if self._closed:
                return
            self._closed = True
            try:
                if revoked:
                    frame = RevokedFrame(id=self.next_id(), p=EmptyPayload())
                    await self.socket.send(encode_frame(frame))
                await self.socket.close(int(code))
            except SocketClosed:
                pass


@dataclass(frozen=True, slots=True)
class RoutedDevice:
    owner: UUID
    target: UUID
    connection: UUID
    link: UUID
    busy: bool
    mbps: float | None


def _via(features: frozenset[str]) -> UUID | None:
    tags = [f[4:] for f in features if f.startswith("via.")]
    if len(tags) != 1 or len(tags[0]) != 32:
        return None
    try:
        link = UUID(hex=tags[0])
    except ValueError:
        return None
    return link if link.hex == tags[0] else None


@dataclass(frozen=True, slots=True)
class TransferRate:
    owner: UUID
    link: UUID
    target: UUID
    probed_at: datetime
    mbps: float


@dataclass(slots=True)
class _Session:
    wire: _Wire
    store: DeviceLinkStore
    link: DeviceLink
    identity: CertificateIdentity
    catalog_at: datetime | None = None
    renewal_id: int | None = None
    renewal_issued: bool = False
    pings: deque[int] = field(default_factory=lambda: deque(maxlen=3))
    features: frozenset[str] = frozenset()
    pending: dict[int, _Pending] = field(default_factory=dict)
    touched: float = 0.0
    last_work: datetime | None = None
    mbps: float | None = None
    confirmed: tuple[UUID, UUID, datetime] | None = None
    measurement: tuple[int, float, asyncio.Future[float]] | None = None
    calls: set["asyncio.Task[None]"] = field(default_factory=set)


_NOT_WORK = ("relay.probe", "system.status", "client.status", "client.sdk", "background.wait")


class DeviceLinks:
    def __init__(
        self, authority: DeviceAuthority, clock: Clock, ids: IdSource, *, heartbeat_s: int = 25
    ) -> None:
        self._authority = authority
        self._clock = clock
        self._ids = ids
        self._heartbeat_s = heartbeat_s
        self._active: dict[UUID, _Session] = {}
        self._rates: OrderedDict[tuple[UUID, UUID], TransferRate] = OrderedDict()
        self._attach_locks = tuple(asyncio.Lock() for _ in range(64))
        self._reconnects: OrderedDict[UUID, deque[float]] = OrderedDict()
        self._hooks: set[asyncio.Task[None]] = set()
        self.on_inventory: Callable[[UUID, UUID], Awaitable[None]] | None = None
        self.on_online: Callable[[UUID, UUID], Awaitable[None]] | None = None
        """Called with (owner, device) when a device that offers invocation connects."""
        self.on_outbox: Callable[[UUID, UUID, OutboxBatch], Awaitable[OutboxAck]] | None = None
        self.on_call: CallHandler | None = None
        """Serves tool calls a device makes for the operation it is running."""

    def _timestamp(self) -> int:
        return int(self._clock.now().timestamp() * 1000)

    def _admit(self, device_id: UUID) -> None:
        now = monotonic()
        recent = self._reconnects.pop(device_id, deque())
        while recent and recent[0] <= now - _RECONNECT_WINDOW:
            recent.popleft()
        self._reconnects[device_id] = recent
        if len(self._reconnects) > _RECONNECT_TRACKED:
            self._reconnects.popitem(last=False)
        if len(recent) >= _RECONNECT_LIMIT:
            raise ProtocolError(CloseCode.RECONNECT_RATE_LIMITED, "Device reconnect limit reached")
        recent.append(now)

    async def _authenticate(
        self,
        wire: _Wire,
        found: DeviceIdentity,
        hello: HelloFrame,
        *,
        peer_certificate: bytes | None,
        challenge: bool,
    ) -> CertificateIdentity:
        if found.registration.revoked_at is not None:
            raise CertificateError("Device credential is unavailable")
        if challenge:
            payload = ChallengePayload(nonce=secrets.token_bytes(32), server_time=self._timestamp())
            request_id = await wire.send(ChallengeFrame(id=0, re=hello.id, p=payload))
            proof = await wire.receive(_HANDSHAKE_TIMEOUT)
            if not isinstance(proof, ProofFrame) or proof.re != request_id:
                raise CertificateError("Device signature proof is unavailable")
            return self._verify_proof(
                found,
                proof,
                proof_message(payload.nonce, found.registration.device_id, payload.server_time),
            )
        if peer_certificate is None:
            raise CertificateError("Client certificate is required")
        try:
            leaf = x509.load_der_x509_certificate(peer_certificate)
        except ValueError:
            raise CertificateError("Client certificate is invalid") from None
        identity = self._authority.identify(leaf)
        candidate = (
            found.pending
            if found.pending and identity.serial == found.pending.registration.serial
            else found
        )
        identity.require_current(candidate.registration, self._clock.now())
        return identity

    def _verify_proof(
        self, found: DeviceIdentity, proof: ProofFrame, message: bytes
    ) -> CertificateIdentity:
        now = self._clock.now()
        for candidate in (found, found.pending):
            if (
                candidate is None
                or not candidate.expires_at - CERTIFICATE_LIFETIME <= now < candidate.expires_at
            ):
                continue
            record = candidate.registration
            try:
                Ed25519PublicKey.from_public_bytes(record.public_key).verify(
                    proof.p.signature, message
                )
            except (InvalidSignature, ValueError):
                continue
            return CertificateIdentity(
                record.device_id,
                record.owner_id,
                record.public_key,
                record.serial,
                candidate.expires_at - CERTIFICATE_LIFETIME,
                candidate.expires_at,
            )
        raise CertificateError("Device signature proof is invalid")

    async def serve(
        self,
        socket: DeviceSocket,
        store: DeviceLinkStore,
        *,
        peer_certificate: bytes | None = None,
        challenge: bool = False,
    ) -> None:
        wire = _Wire(socket)
        session: _Session | None = None
        try:
            hello = await wire.receive(_HANDSHAKE_TIMEOUT)
            if not isinstance(hello, HelloFrame):
                raise ProtocolError(CloseCode.INVALID_FRAME, "Hello is required")
            version = negotiate_version(hello.p.versions)
            device_id = UUID(hello.p.device_id)
            found = await store.identity(device_id)
            if found is None:
                raise CertificateError("Device registration is unavailable")
            identity = await self._authenticate(
                wire, found, hello, peer_certificate=peer_certificate, challenge=challenge
            )
            self._admit(device_id)
            job_features = tuple(
                sorted({"invoke.v1", "jobs.v1", "shell"}.intersection(hello.p.features))
            )
            link = DeviceLink(device_id, self._ids(), identity.serial, job_features)
            async with self._attach_locks[device_id.int % len(self._attach_locks)]:
                if not await store.change_link(link, "attach", self._clock.now()):
                    raise CertificateError("Device registration is unavailable")
                features = frozenset(hello.p.features)
                if (
                    self.on_outbox is None
                    or "jobs.v1" not in features
                    or INVOKE_FEATURE not in features
                ):
                    features = features.difference({"outbox"})
                if not {INVOKE_FEATURE, "relay.v1"} <= features:
                    features = features.difference({"relay.enroll.v1"})
                if INVOKE_FEATURE not in features:
                    features = features.difference({"connector.stdio.v1"})
                if self.on_call is None or INVOKE_FEATURE not in features:
                    features = features.difference({CALL_FEATURE})
                if CALL_FEATURE not in features or "acp" not in features:
                    features = features.difference({BRIEF_FEATURE, "duty.v1", "duty.web.v1"})
                session = _Session(wire, store, link, identity, features=features)
                previous = self._active.get(device_id)
                self._active[device_id] = session
            if previous is not None:
                await previous.wire.close(CloseCode.CONNECTION_REPLACED)
            await wire.send(
                WelcomeFrame(
                    id=0,
                    re=hello.id,
                    p=WelcomePayload(
                        version=version,
                        features=[
                            feature
                            for feature in (
                                INVOKE_FEATURE,
                                CALL_FEATURE,
                                "duty.v1",
                                "duty.web.v1",
                                BRIEF_FEATURE,
                                "files.v2",
                                "files.links.v1",
                                "transfer.v1",
                                "transfer.direct.v1",
                                "system.status.v1",
                                "agent.quota.v1",
                                "agent.models.v1",
                                "client.update.v1",
                                "client.sdk.v1",
                                "jobs.v1",
                                "outbox",
                                "guest.v1",
                                "proxy.v1",
                                "relay.v1",
                                "relay.enroll.v1",
                                "agents.v1",
                                "agent.patch.v1",
                                "connector.stdio.v1",
                                "proxy.ws.v1",
                                "remote.v1",
                            )
                            if feature in session.features
                        ],
                        heartbeat_s=self._heartbeat_s,
                        server_time=self._timestamp(),
                    ),
                )
            )
            if self.on_online is not None and INVOKE_FEATURE in session.features:
                if self.on_inventory is not None:
                    session.catalog_at = self._clock.now()
                task = asyncio.create_task(_quietly(self.on_online(identity.owner_id, device_id)))
                self._hooks.add(task)
                task.add_done_callback(self._hooks.discard)
            await self._connected(session)
        except ProtocolError as rejected:
            await wire.close(rejected.close_code)
        except CertificateError:
            await wire.close(CloseCode.INVALID_IDENTITY)
        except TimeoutError:
            await wire.close(CloseCode.HEARTBEAT_TIMEOUT)
        except SocketClosed:
            pass
        finally:
            if session is not None:
                if session.measurement and not session.measurement[2].done():
                    session.measurement[2].set_exception(DeviceUnavailable("Relay disconnected"))
                for pending in session.pending.values():
                    if not pending.result.done():
                        pending.result.set_exception(DeviceUnavailable("The device disconnected"))
                session.pending.clear()
                for call in session.calls:
                    call.cancel()
                device_id = session.link.device_id
                if self._active.get(device_id) is session:
                    del self._active[device_id]
                await store.change_link(session.link, "detach", self._clock.now())

    def connection(self, owner: UUID, device: UUID) -> UUID | None:
        live = self._active.get(device)
        if (
            live
            and live.identity.owner_id == owner
            and live.identity.expires_at > self._clock.now()
        ):
            return live.link.connection_id
        return None

    def confirm(self, d: RoutedDevice, source: UUID, connection: UUID, stamp: datetime) -> bool:
        if (
            self.connection(d.owner, source) != connection
            or self.connection(d.owner, d.target) != d.connection
        ):
            return False
        live = self._active[d.target]
        if _via(live.features) != d.link:
            return False
        live.confirmed = (source, connection, stamp)
        return True

    def confirmed(
        self, owner: UUID, source: UUID, target: UUID, link: UUID, stamp: datetime
    ) -> bool:
        live = self._active.get(target)
        connection = self.connection(owner, source)
        return bool(
            connection
            and live
            and self.connection(owner, target)
            and _via(live.features) == link
            and live.confirmed == (source, connection, stamp)
        )

    def transfer_meter(self, owner: UUID, device: UUID) -> Callable[[int], None] | None:
        live = self._active.get(device)
        if not live or live.identity.owner_id != owner or not (link := _via(live.features)):
            return None
        started = perf_counter()

        def record(size: int) -> None:
            elapsed = perf_counter() - started
            if size < 16384 or elapsed <= 0:
                return
            speed = size * 8 / elapsed / 1_000_000
            if not 0 < speed <= 1_000_000:
                return
            live.mbps = speed if live.mbps is None else 0.75 * live.mbps + 0.25 * speed
            if live.confirmed is None:
                return
            stamp = live.confirmed[2]
            key = (owner, link)
            previous = self._rates.get(key)
            if previous is None or previous.probed_at <= stamp:
                self._rates[key] = TransferRate(owner, link, device, stamp, live.mbps)
                self._rates.move_to_end(key)
                if len(self._rates) > 4096:
                    self._rates.popitem(last=False)

        return record

    def rates(self) -> list[TransferRate]:
        return list(self._rates.values())

    def collected(self, sample: TransferRate) -> None:
        key = (sample.owner, sample.link)
        if self._rates.get(key) is sample:
            del self._rates[key]

    def routed(self) -> list[RoutedDevice]:
        now = self._clock.now()
        live = []
        for device, session in self._active.items():
            via = _via(session.features)
            if not via or session.identity.expires_at <= now:
                continue
            recent = session.last_work is not None and now - session.last_work < timedelta(
                minutes=1
            )
            live.append(
                RoutedDevice(
                    session.identity.owner_id,
                    device,
                    session.link.connection_id,
                    via,
                    bool(session.pending) or recent,
                    session.mbps,
                )
            )
        return live

    def relays(self) -> list[tuple[UUID, UUID, UUID]]:
        """Owner, device and connection of every online device that can open a relay."""
        now = self._clock.now()
        return [
            (session.identity.owner_id, device, session.link.connection_id)
            for device, session in self._active.items()
            if "relay.v1" in session.features and session.identity.expires_at > now
        ]

    def connected(self) -> list[tuple[UUID, UUID, frozenset[str]]]:
        """Owner, device and features of every online device."""
        now = self._clock.now()
        return [
            (session.identity.owner_id, device, session.features)
            for device, session in self._active.items()
            if session.identity.expires_at > now
        ]

    def _routed_session(self, target: RoutedDevice) -> _Session:
        session = self._active.get(target.target)
        if (
            not session
            or session.link.connection_id != target.connection
            or session.identity.owner_id != target.owner
            or _via(session.features) != target.link
            or self._clock.now() >= session.identity.expires_at
        ):
            raise DeviceUnavailable("Relay target disconnected")
        return session

    async def route_rtt(self, target: RoutedDevice) -> float:
        """Measure an authenticated round trip through the relay all the way to the target."""
        session = self._routed_session(target)
        if not await session.store.current_link(session.link) or session.measurement:
            raise DeviceUnavailable("Relay target unavailable")
        answer: asyncio.Future[float] = asyncio.get_running_loop().create_future()

        def track(number: int) -> None:
            session.pings.append(number)
            session.measurement = (number, perf_counter(), answer)

        try:
            async with asyncio.timeout(5):
                await session.wire.send(
                    PingFrame(id=0, p=TimestampPayload(ts=self._timestamp())), on_id=track
                )
                latency = await answer
            if not await session.store.current_link(session.link):
                raise DeviceUnavailable("Relay target changed")
            self._routed_session(target)
            return round(latency * 1000, 3)
        except SocketClosed:
            raise DeviceUnavailable("Relay target disconnected") from None
        finally:
            if session.measurement and session.measurement[2] is answer:
                session.measurement = None

    def online(self, owner_id: UUID, device_id: UUID) -> frozenset[str] | None:
        """The connected device's features, or ``None`` when it is not online for this owner."""
        session = self._active.get(device_id)
        if session is None or session.identity.owner_id != owner_id:
            return None
        return session.features

    async def invoke(
        self,
        owner_id: UUID,
        device_id: UUID,
        op: str,
        args: dict[str, JsonValue],
        *,
        run_id: UUID,
        lease_epoch: int | None = None,
        timeout_s: float = 600,
        listener: InvokeListener | None = None,
        before_send: Callable[[], Awaitable[None]] | None = None,
    ) -> ResultPayload:
        """Run an operation on a connected device of the owner and wait for its result."""
        session = self._active.get(device_id)
        if (
            session is None
            or session.identity.owner_id != owner_id
            or INVOKE_FEATURE not in session.features
        ):
            raise DeviceUnavailable("The device is not online")
        if op == "compute.job" and (
            "jobs.v1" not in session.features or not lease_epoch or lease_epoch < 1
        ):
            raise DeviceUnavailable("Device jobs require a negotiated lease")

        guest = op.startswith("guest.")
        if guest and "guest.v1" not in session.features:
            raise DeviceUnavailable("Guest jobs were not negotiated")

        stdio = op.startswith("connector.")
        if stdio and (
            op not in {"connector.open", "connector.call", "connector.close"}
            or "connector.stdio.v1" not in session.features
            or args.get("session") != run_id.hex
            or before_send is None
        ):
            raise DeviceUnavailable("Device connector unavailable")

        async def check_link() -> None:
            if (
                lease_epoch is not None or guest or stdio or op in {"agent.patch", "relay.enroll"}
            ) and (
                self._clock.now() >= session.identity.expires_at
                or not await session.store.current_link(session.link)
                or self._active.get(device_id) is not session
            ):
                raise DeviceUnavailable("Job connection is no longer current")

        await check_link()
        if op.startswith("files.") and (
            op in ("files.stat", "files.search")
            or "base_hash" in args
            or args.get("service") == "files.v2"
        ):
            if (
                "files.v2" not in session.features
                or self._clock.now() >= session.identity.expires_at
                or not await session.store.current_link(session.link)
                or self._active.get(device_id) is not session
            ):
                raise DeviceUnavailable("File service unavailable")
        if op == "agent.patch" and (
            "agent.patch.v1" not in session.features or args.get("session_key") != run_id.hex
        ):
            raise DeviceUnavailable("Patch delivery unavailable")
        if op in ("agent.catalog", "agent.patch") and (
            "agents.v1" not in session.features
            or self._clock.now() >= session.identity.expires_at
            or not await session.store.current_link(session.link)
        ):
            raise DeviceUnavailable("Catalog unavailable")
        if op.startswith("relay.") and (
            "relay.v1" not in session.features
            or (op == "relay.enroll" and "relay.enroll.v1" not in session.features)
            or self._clock.now() >= session.identity.expires_at
            or not await session.store.current_link(session.link)
            or self._active.get(device_id) is not session
        ):
            raise DeviceUnavailable("Relay connection unavailable")
        if op.startswith("transfer.") and (
            "transfer.direct.v1" not in session.features
            or self._clock.now() >= session.identity.expires_at
            or not await session.store.current_link(session.link)
            or self._active.get(device_id) is not session
        ):
            raise DeviceUnavailable("The device cannot copy directly")
        if op.startswith("background.") and "background.v1" not in session.features:
            raise DeviceUnavailable("The device client cannot keep commands running")
        if op == "system.status" and "system.status.v1" not in session.features:
            raise DeviceUnavailable("The device client cannot report its status")
        if op == "agent.quota" and "agent.quota.v1" not in session.features:
            raise DeviceUnavailable("The device client cannot report agent quotas")
        if op == "agent.models" and "agent.models.v1" not in session.features:
            raise DeviceUnavailable("The device client cannot list agent models")
        if op.startswith("proxy.") and (
            "proxy.v1" not in session.features
            or (op.startswith("proxy.ws.") and "proxy.ws.v1" not in session.features)
            or self._clock.now() >= session.identity.expires_at
            or not await session.store.current_link(session.link)
            or self._active.get(device_id) is not session
        ):
            raise DeviceUnavailable("The device cannot open local web services")
        if op.startswith("remote.") and (
            "remote.v1" not in session.features
            or self._clock.now() >= session.identity.expires_at
            or not await session.store.current_link(session.link)
            or self._active.get(device_id) is not session
        ):
            raise DeviceUnavailable("The device cannot open remote sessions")
        if op == "agent.run" and ("brief" in args or "fallback_brief" in args):
            if BRIEF_FEATURE not in session.features or lease_epoch is None or lease_epoch < 0:
                raise DeviceUnavailable("The device cannot receive a session brief")
            if (
                self._clock.now() >= session.identity.expires_at
                or not await session.store.current_link(session.link)
            ):
                await self._close_stale(session)
                raise DeviceUnavailable("The connection is no longer current")
            if self._active.get(device_id) is not session:
                raise DeviceUnavailable("The connection was replaced")
        pending = _Pending(
            asyncio.get_running_loop().create_future(),
            listener,
            run_id,
            lease_epoch if op == "agent.run" else None,
        )
        if op not in _NOT_WORK:
            session.last_work = self._clock.now()
        frame_id = -1

        def track(number: int) -> None:
            nonlocal frame_id
            frame_id = number
            session.pending[number] = pending

        async def revalidate() -> None:
            # A version or link may be withdrawn while queued behind another frame.
            # Release all database transactions before writing to the socket.
            required = (
                {INVOKE_FEATURE, "connector.stdio.v1"}
                if stdio
                else {INVOKE_FEATURE, CALL_FEATURE, "acp", "duty.v1"}
                if op == "agent.run" and args.get("duty") is True
                else {"files.v2", "transfer.v1"}
            )
            async with asyncio.timeout(5):
                if (
                    not required.issubset(session.features)
                    or not await session.store.current_link(session.link)
                    or self._clock.now() >= session.identity.expires_at
                    or self._active.get(device_id) is not session
                ):
                    raise DeviceUnavailable("The transfer connection changed")
                if before_send is not None:
                    await before_send()
                if stdio:
                    await check_link()

        try:
            await session.wire.send(
                InvokeFrame(
                    id=0,
                    p=InvokePayload(
                        op=op, args=args, run_id=str(run_id), lease_epoch=lease_epoch or 0
                    ),
                ),
                on_id=track,
                before_send=revalidate if before_send is not None else None,
            )
            result = await asyncio.wait_for(asyncio.shield(pending.result), timeout_s)
            await check_link()
            return result
        except SocketClosed:
            raise DeviceUnavailable("The device disconnected") from None
        except (TimeoutError, asyncio.CancelledError):
            pending.stop_calls()
            if frame_id >= 0:
                await self._cancel(session, frame_id, run_id)
                if op == "agent.run":
                    await asyncio.wait({pending.result}, timeout=AGENT_CANCEL_WAIT_S)
            raise
        finally:
            session.pending.pop(frame_id, None)
            pending.stop_calls()
            if pending.calls:
                await asyncio.gather(*pending.calls, return_exceptions=True)

    async def _cancel(self, session: _Session, invoke_id: int, run_id: UUID) -> None:
        try:
            await session.wire.send(
                InvokeFrame(
                    id=0,
                    p=InvokePayload(
                        op=CANCEL_OP, args={"invoke": invoke_id}, run_id=str(run_id), lease_epoch=0
                    ),
                )
            )
        except SocketClosed:
            pass

    async def _reply(self, session: _Session, frame: Frame) -> None:
        pending = session.pending.get(frame.re) if frame.re is not None else None
        if pending is None or pending.result.done():
            return  # A late answer to a cancelled or timed-out invocation.
        if isinstance(frame, ResultFrame):
            pending.stop_calls()
            pending.result.set_result(frame.p)
            return
        if pending.listener is None:
            return
        if isinstance(frame, ProgressFrame):
            event = InvokeEvent("progress", frame.p.message, percent=frame.p.percent)
        elif isinstance(frame, LogFrame):
            event = InvokeEvent("log", frame.p.message, level=frame.p.level)
        else:
            return
        try:
            await pending.listener(event)
        except Exception:  # noqa: BLE001 - a listener must not break the device session.
            pass

    async def _call(self, session: _Session, frame: CallFrame) -> None:
        """Serve a tool call in the background; refusals answer at once."""
        pending = session.pending.get(frame.re)
        handler = self.on_call
        if (
            pending is None
            or pending.result.done()
            or handler is None
            or CALL_FEATURE not in session.features
        ):
            await self._answer(session, frame.id, "No running operation can take tool calls")
            return
        epoch = pending.agent_epoch
        if epoch is None or self._active.get(session.link.device_id) is not session:
            await self._answer(session, frame.id, "The operation is no longer running")
            return
        if len(session.calls) >= MAX_CALLS:
            await self._answer(session, frame.id, "Too many tool calls at once")
            return
        owner = session.identity.owner_id
        device = session.link.device_id
        run_id = pending.run_id

        async def serve() -> None:
            try:
                if (
                    self._clock.now() >= session.identity.expires_at
                    or not await session.store.current_link(session.link)
                ):
                    await self._close_stale(session)
                    return
                if pending.agent_epoch is None or self._active.get(device) is not session:
                    return
                result = await handler(
                    owner, device, run_id, epoch, frame.p.tool, dict(frame.p.args)
                )
            except Exception:  # noqa: BLE001 - one failed call must not end the session.
                result = CallResultPayload(ok=False, error="The tool failed")
            try:
                if pending.agent_epoch is not None and self._active.get(device) is session:
                    await session.wire.send(CallResultFrame(id=0, re=frame.id, p=result))
            except SocketClosed:
                pass

        task = asyncio.create_task(serve())
        pending.calls.add(task)
        task.add_done_callback(pending.calls.discard)
        session.calls.add(task)
        task.add_done_callback(session.calls.discard)

    async def _answer(self, session: _Session, call_id: int, error: str) -> None:
        payload = CallResultPayload(ok=False, error=error)
        try:
            await session.wire.send(CallResultFrame(id=0, re=call_id, p=payload))
        except SocketClosed:
            pass

    async def refresh(self, device_id: UUID) -> None:
        session = self._active.get(device_id)
        if session is not None and not await session.store.current_link(session.link):
            await self._close_stale(session)

    async def _close_stale(self, session: _Session) -> None:
        found = await session.store.identity(session.link.device_id)
        if (
            found is None
            or found.registration.revoked_at is not None
            or self._clock.now() >= found.expires_at
        ):
            await session.wire.close(CloseCode.INVALID_IDENTITY, revoked=True)
        else:
            await session.wire.close(CloseCode.CONNECTION_REPLACED)

    async def _connected(self, session: _Session) -> None:
        wire = session.wire
        quiet = 0
        while True:
            if (
                session.renewal_id is None
                and not session.renewal_issued
                and session.identity.renewal_due(self._clock.now())
            ):
                session.renewal_id = await wire.send(RenewFrame(id=0, p=EmptyPayload()))
            try:
                frame = await wire.receive(self._heartbeat_s)
                received_at = perf_counter()
            except TimeoutError:
                quiet += 1
                if quiet >= 3:
                    raise
                if (
                    self._clock.now() >= session.identity.expires_at
                    or not await session.store.current_link(session.link)
                ):
                    await self._close_stale(session)
                    return
                await wire.send(
                    PingFrame(id=0, p=TimestampPayload(ts=self._timestamp())),
                    on_id=session.pings.append,
                )
                continue
            quiet = 0
            if isinstance(frame, OutboxBatchFrame):
                if "outbox" not in session.features or not self.on_outbox:
                    raise ProtocolError(CloseCode.INVALID_FRAME, "Offline sync was not negotiated")
                if (
                    self._active.get(session.link.device_id) is not session
                    or self._clock.now() >= session.identity.expires_at
                    or not await session.store.current_link(session.link)
                ):
                    await self._close_stale(session)
                    return
                ack = await self.on_outbox(
                    session.identity.owner_id, session.link.device_id, frame.p
                )
                await wire.send(OutboxAckFrame(id=0, re=frame.id, p=ack))
                if monotonic() - session.touched < _TOUCH_EVERY:
                    continue
            if isinstance(frame, InventoryFrame):
                if not await self._inventory(session, frame):
                    return
                continue
            if isinstance(frame, (ResultFrame, ProgressFrame, LogFrame)):
                await self._reply(session, frame)
                if monotonic() - session.touched < _TOUCH_EVERY:
                    continue
            if isinstance(frame, CallFrame):
                await self._call(session, frame)
                if monotonic() - session.touched < _TOUCH_EVERY:
                    continue
            if not await session.store.change_link(session.link, "touch", self._clock.now()):
                await self._close_stale(session)
                return
            session.touched = monotonic()
            if isinstance(
                frame, (ResultFrame, ProgressFrame, LogFrame, CallFrame, OutboxBatchFrame)
            ):
                continue
            if isinstance(frame, PingFrame):
                await wire.send(PongFrame(id=0, re=frame.id, p=frame.p))
            elif isinstance(frame, PongFrame):
                if frame.re is None or frame.re not in session.pings:
                    raise ProtocolError(
                        CloseCode.INVALID_FRAME, "Pong must refer to a pending ping"
                    )
                session.pings.remove(frame.re)
                if session.measurement and session.measurement[0] == frame.re:
                    _, since, future = session.measurement
                    if not future.done():
                        future.set_result(received_at - since)
            elif isinstance(frame, RenewCSRFrame):
                await self._renew(session, frame)
            else:
                raise ProtocolError(CloseCode.INVALID_FRAME, "Frame is unavailable in this session")

    async def _inventory(self, session: _Session, frame: InventoryFrame) -> bool:
        now = self._clock.now()
        try:
            updated = await session.store.update_inventory(
                session.link, now, lambda current: apply_report(current, frame.p, now)
            )
        except ValueError:
            await session.wire.send(
                ErrorFrame(
                    id=0,
                    re=frame.id,
                    p=ErrorPayload(
                        code=ErrorCode.VALIDATION_FAILED, message="Inventory report is invalid"
                    ),
                )
            )
            return True
        if not updated:
            await self._close_stale(session)
        elif (
            self.on_inventory is not None
            and "agents.v1" in session.features
            and (session.catalog_at is None or (now - session.catalog_at).total_seconds() >= 60)
        ):
            session.catalog_at = now
            task = asyncio.create_task(
                _quietly(self.on_inventory(session.identity.owner_id, session.link.device_id))
            )
            self._hooks.add(task)
            task.add_done_callback(self._hooks.discard)
        return updated

    async def _renew(self, session: _Session, frame: RenewCSRFrame) -> None:
        if session.renewal_id is None or frame.re != session.renewal_id:
            raise ProtocolError(CloseCode.INVALID_FRAME, "Renewal request is unavailable")
        current = await session.store.identity(session.link.device_id)
        if current is None:
            raise CertificateError("Device registration is unavailable")
        new = self._authority.renew(
            session.identity, current.registration, frame.p.csr.encode("ascii")
        )
        if not await session.store.stage_certificate(session.link, new.identity, self._clock.now()):
            raise CertificateError("Device registration has changed")
        session.renewal_id = None
        session.renewal_issued = True
        await session.wire.send(
            RenewedFrame(
                id=0,
                re=frame.id,
                p=RenewedPayload(certificate_pem=new.pem.decode("ascii")),
            )
        )
