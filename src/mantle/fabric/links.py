"""Authenticate registered devices and own the lifetime of their protocol sessions."""

import asyncio
import secrets
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from itertools import count
from time import monotonic
from typing import Protocol
from uuid import UUID

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from mantle_protocol import (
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
    PingFrame,
    PongFrame,
    ProofFrame,
    ProtocolError,
    RenewCSRFrame,
    RenewedFrame,
    RenewedPayload,
    RenewFrame,
    RevokedFrame,
    TimestampPayload,
    WelcomeFrame,
    WelcomePayload,
    decode_frame,
    encode_frame,
    negotiate_version,
    proof_message,
)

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

    async def send(self, frame: Frame) -> None:
        async with self._sending:
            if self._closed:
                raise SocketClosed
            await self.socket.send(encode_frame(frame))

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


@dataclass(slots=True)
class _Session:
    wire: _Wire
    store: DeviceLinkStore
    link: DeviceLink
    identity: CertificateIdentity
    renewal_id: int | None = None
    renewal_issued: bool = False
    pings: deque[int] = field(default_factory=lambda: deque(maxlen=3))


class DeviceLinks:
    def __init__(
        self, authority: DeviceAuthority, clock: Clock, ids: IdSource, *, heartbeat_s: int = 25
    ) -> None:
        self._authority = authority
        self._clock = clock
        self._ids = ids
        self._heartbeat_s = heartbeat_s
        self._active: dict[UUID, _Session] = {}
        self._attach_locks = tuple(asyncio.Lock() for _ in range(64))
        self._reconnects: OrderedDict[UUID, deque[float]] = OrderedDict()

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
            request = ChallengeFrame(id=wire.next_id(), re=hello.id, p=payload)
            await wire.send(request)
            proof = await wire.receive(_HANDSHAKE_TIMEOUT)
            if not isinstance(proof, ProofFrame) or proof.re != request.id:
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
            link = DeviceLink(device_id, self._ids(), identity.serial)
            async with self._attach_locks[device_id.int % len(self._attach_locks)]:
                if not await store.change_link(link, "attach", self._clock.now()):
                    raise CertificateError("Device registration is unavailable")
                session = _Session(wire, store, link, identity)
                previous = self._active.get(device_id)
                self._active[device_id] = session
            if previous is not None:
                await previous.wire.close(CloseCode.CONNECTION_REPLACED)
            await wire.send(
                WelcomeFrame(
                    id=wire.next_id(),
                    re=hello.id,
                    p=WelcomePayload(
                        version=version,
                        features=[],
                        heartbeat_s=self._heartbeat_s,
                        server_time=self._timestamp(),
                    ),
                )
            )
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
                device_id = session.link.device_id
                if self._active.get(device_id) is session:
                    del self._active[device_id]
                await store.change_link(session.link, "detach", self._clock.now())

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
                session.renewal_id = wire.next_id()
                await wire.send(RenewFrame(id=session.renewal_id, p=EmptyPayload()))
            try:
                frame = await wire.receive(self._heartbeat_s)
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
                ping = wire.next_id()
                session.pings.append(ping)
                await wire.send(PingFrame(id=ping, p=TimestampPayload(ts=self._timestamp())))
                continue
            quiet = 0
            if isinstance(frame, InventoryFrame):
                if not await self._inventory(session, frame):
                    return
                continue
            if not await session.store.change_link(session.link, "touch", self._clock.now()):
                await self._close_stale(session)
                return
            if isinstance(frame, PingFrame):
                await wire.send(PongFrame(id=wire.next_id(), re=frame.id, p=frame.p))
            elif isinstance(frame, PongFrame):
                if frame.re is None or frame.re not in session.pings:
                    raise ProtocolError(
                        CloseCode.INVALID_FRAME, "Pong must refer to a pending ping"
                    )
                session.pings.remove(frame.re)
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
                    id=session.wire.next_id(),
                    re=frame.id,
                    p=ErrorPayload(
                        code=ErrorCode.VALIDATION_FAILED, message="Inventory report is invalid"
                    ),
                )
            )
            return True
        if not updated:
            await self._close_stale(session)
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
                id=session.wire.next_id(),
                re=frame.id,
                p=RenewedPayload(certificate_pem=new.pem.decode("ascii")),
            )
        )
