"""Maintain the v4 session and activate a renewed certificate on successful reconnect."""

import asyncio
import json
import os
import random
import select
import ssl
import sys
import tempfile
from collections.abc import AsyncIterator, Callable
from contextlib import ExitStack, asynccontextmanager
from dataclasses import dataclass
from itertools import count
from pathlib import Path
from time import time
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
from uuid import UUID

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from mantle_protocol import (
    MAX_FRAME_BYTES,
    CallFrame,
    CallPayload,
    CallResultFrame,
    CallResultPayload,
    ChallengeFrame,
    CloseCode,
    ErrorCode,
    ErrorFrame,
    ErrorPayload,
    Frame,
    HelloFrame,
    HelloPayload,
    InventoryFrame,
    InventoryPayload,
    InvokeFrame,
    LogFrame,
    LogPayload,
    OutboxAck,
    OutboxAckFrame,
    OutboxBatchFrame,
    OutboxItem,
    PingFrame,
    PongFrame,
    ProgressFrame,
    ProgressPayload,
    ProofFrame,
    ProofPayload,
    ProtocolError,
    RenewCSRFrame,
    RenewCSRPayload,
    RenewedFrame,
    RenewFrame,
    ResultFrame,
    ResultPayload,
    RevokedFrame,
    TimestampPayload,
    WelcomeFrame,
    decode_frame,
    encode_frame,
    inventory_digest,
    proof_message,
)
from mantle_protocol import (
    VERSION as DEVICE_PROTOCOL,
)
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

from . import VERSION
from .enrollment import _url, make_csr, tls_context, verify_certificate
from .errors import AlreadyRunning, DeviceError, OperationError
from .features import advertised_features
from .inventory import JsonObject, collect_inventory
from .local_model import LocalModel
from .storage import Configuration, Enrollment, PreviousCredential, _read, atomic_write
from .update import TRIAL_S, ClientUpdate, NotConnected, RestartNeeded

if TYPE_CHECKING:
    from .operations import Emit, Operations, ToolCall
    from .outbox import Outbox
    from .proxy_socket import Sockets
    from .relay import Relays

_REFRESH_SECONDS = 86400
CANCEL_OP = "invoke.cancel"
CALL_FEATURE = "call.v1"
BRIEF_FEATURE = "brief.v1"


class _Reconnect(Exception):
    """The new credential is saved and must be authenticated on a fresh connection."""


class _Revoked(DeviceError):
    """The server has explicitly withdrawn the device registration."""


@dataclass
class _OutgoingRenewal:
    request_id: int
    signer: Ed25519PrivateKey


class _UnopenedService:
    async def close(self) -> None:
        """An operation service that has not been opened holds no resources."""


_UNOPENED = _UnopenedService()


class _ConnectionOperations:
    """Keep negotiated features available before loading the first operation."""

    def __init__(
        self, directory: Path, via_port: int | None, updates: ClientUpdate | None = None
    ) -> None:
        self.updates = updates or ClientUpdate(directory)
        self._directory = directory
        self._via_port = via_port
        self._local_model = LocalModel.from_environment()
        self._operations: Operations | None = None

    def features(self) -> tuple[str, ...]:
        return advertised_features(self._local_model)

    @property
    def sockets(self) -> "Sockets | _UnopenedService":
        return self._operations.sockets if self._operations else _UNOPENED

    @property
    def relays(self) -> "Relays | _UnopenedService":
        return self._operations.relays if self._operations else _UNOPENED

    def close_transfers(self, *, reconnect: bool = False) -> None:
        if self._operations is not None:
            self._operations.close_transfers(reconnect=reconnect)

    async def run(
        self, op: str, args: dict[str, Any], emit: "Emit", call: "ToolCall | None"
    ) -> object:
        if op == "client.sdk":
            from . import sdk

            return await sdk.run(self._directory, args)
        if op.startswith("client."):
            return await self.updates.run(op, args)
        if self._operations is None:
            from .operations import Operations

            self._operations = Operations(self._directory, local_model=self._local_model)
            self._operations.relays.upstream = self._via_port
        return await self._operations.run(op, args, emit, call)


type SessionOperations = Operations | _ConnectionOperations


class _Wire:
    def __init__(self, socket: ClientConnection) -> None:
        self._socket = socket
        self.next_id = count(1).__next__
        self._last = -1
        self._sending = asyncio.Lock()
        self.calls_allowed = False
        self.briefs_allowed = False
        self.files_v2 = False
        self.jobs_v1 = False
        self.journal: Outbox | None = None
        self.sent: tuple[int, asyncio.Future[OutboxAck]] | None = None
        self.negotiated: frozenset[str] = frozenset()
        self.calls: dict[int, asyncio.Future[CallResultPayload]] = {}
        self.waits: set[int] = set()

    async def flush(self, journal: "Outbox") -> None:
        while True:
            journal.changed.clear()
            batch = await asyncio.to_thread(journal.batch)
            if not batch:
                await journal.changed.wait()
                continue
            answer: asyncio.Future[OutboxAck] = asyncio.get_running_loop().create_future()
            try:
                async with self._sending:
                    number = self.next_id()
                    self.sent = number, answer
                    await self._socket.send(encode_frame(OutboxBatchFrame(id=number, p=batch)))
                ack = await asyncio.wait_for(answer, 30)
                await asyncio.to_thread(journal.acknowledge, batch, ack)
            except TimeoutError:
                continue
            finally:
                self.sent = None

    async def call(self, invoke_id: int, tool: str, args: dict[str, object]) -> tuple[bool, str]:
        """Ask the gateway to run a Mantle tool for the operation ``invoke_id``."""
        if not self.calls_allowed:
            return False, "This gateway does not take tool calls"
        answer: asyncio.Future[CallResultPayload] = asyncio.get_running_loop().create_future()
        payload = CallPayload(tool=tool, args=args)  # type: ignore[arg-type]
        number: int | None = None
        try:
            async with self._sending:
                number = self.next_id()
                self.calls[number] = answer
                frame = CallFrame(id=number, re=invoke_id, p=payload)
                await self._socket.send(encode_frame(frame))
            result = await asyncio.wait_for(answer, 600)
        finally:
            if number is not None:
                self.calls.pop(number, None)
        return (True, result.content) if result.ok else (False, result.error or "Failed")

    async def receive(self, seconds: int) -> Frame:
        async with asyncio.timeout(seconds):
            raw = await self._socket.recv()
        if not isinstance(raw, bytes):
            raise DeviceError("The gateway sent a non-binary device frame")
        frame = decode_frame(raw)
        if frame.id <= self._last:
            raise DeviceError("The gateway repeated a device frame identifier")
        self._last = frame.id
        return frame

    async def send(self, frame: Frame) -> int:
        """Number the frame as it is sent, so identifiers always increase on the wire."""
        async with self._sending:
            numbered = frame.model_copy(update={"id": self.next_id()})
            await self._socket.send(encode_frame(numbered))
            return numbered.id


def _ssl(config: Configuration, enrolled: Enrollment, key: Ed25519PrivateKey) -> ssl.SSLContext:
    context = tls_context(enrolled.tls_ca_file)
    with tempfile.TemporaryDirectory(dir=config.directory, prefix=".device-tls-") as temporary:
        public = Path(temporary) / "certificate.pem"
        private = Path(temporary) / "key.pem"
        atomic_write(public, enrolled.certificate_pem.encode("ascii"))
        atomic_write(private, key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
        context.load_cert_chain(public, private)
    return context


def _status(config: Configuration, *, online: bool, heartbeat_s: int = 25) -> None:
    value = {"online": online, "checked_at": time(), "heartbeat_s": heartbeat_s}
    atomic_write(config.directory / "connection.json", json.dumps(value).encode("utf-8"))


def connected_recently(directory: Path) -> bool:
    try:
        state = json.loads(_read(directory / "connection.json", 1024))
        return state["online"] is True and time() < state["checked_at"] + 3 * state["heartbeat_s"]
    except (DeviceError, OSError, UnicodeError, TypeError, ValueError, KeyError):
        return False


async def _welcome(
    wire: _Wire, enrolled: Enrollment, key: Ed25519PrivateKey, features: tuple[str, ...]
) -> tuple[int, frozenset[str]]:
    hello = HelloFrame(
        id=0,
        p=HelloPayload(
            versions=[DEVICE_PROTOCOL],
            features=list(features),
            client_version=VERSION,
            device_id=str(enrolled.device_id),
        ),
    )
    hello_id = await wire.send(hello)
    first = await wire.receive(10)
    if isinstance(first, ChallengeFrame):
        if first.re != hello_id:
            raise DeviceError("The gateway challenge does not match this device session")
        signature = key.sign(proof_message(first.p.nonce, enrolled.device_id, first.p.server_time))
        await wire.send(ProofFrame(id=0, re=first.id, p=ProofPayload(signature=signature)))
        first = await wire.receive(10)
    if not isinstance(first, WelcomeFrame) or first.re != hello_id:
        raise DeviceError("The gateway did not accept the device protocol session")
    return first.p.heartbeat_s, frozenset(first.p.features)


async def _inventory(
    wire: _Wire, enrolled: Enrollment, collect: Callable[[tuple[str, ...]], JsonObject]
) -> None:
    inventory = await asyncio.to_thread(collect, enrolled.excluded)
    digest = inventory_digest(inventory, enrolled.excluded)
    payload = InventoryPayload.model_validate(
        {
            "full": True,
            "data": inventory,
            "excluded": list(enrolled.excluded),
            "hash": digest.hex(),
        }
    )
    await wire.send(InventoryFrame(id=0, p=payload))


def _activate_saved(config: Configuration, enrolled: Enrollment) -> Enrollment:
    if enrolled.previous is None:
        return enrolled
    active = enrolled.model_copy(update={"previous": None})
    config.save(active)
    config.vault.delete(enrolled.previous.key)
    return active


def _save_renewal(
    config: Configuration, enrolled: Enrollment, frame: RenewedFrame, issued: _OutgoingRenewal
) -> None:
    verify_certificate(frame.p.certificate_pem, enrolled.ca_pem, enrolled.device_id, issued.signer)
    reference = config.vault.store(issued.signer)
    renewed = enrolled.model_copy(
        update={
            "key": reference,
            "certificate_pem": frame.p.certificate_pem,
            "previous": PreviousCredential(
                key=enrolled.key, certificate_pem=enrolled.certificate_pem
            ),
        }
    )
    try:
        config.save(renewed)
    except BaseException:
        config.vault.delete(reference)
        raise


async def _session(
    wire: _Wire,
    config: Configuration,
    enrolled: Enrollment,
    heartbeat_s: int,
    collect: Callable[[tuple[str, ...]], JsonObject],
    operations: SessionOperations,
) -> None:
    running: dict[int, asyncio.Task[None]] = {}
    await _inventory(wire, enrolled, collect)
    flush = asyncio.create_task(wire.flush(wire.journal)) if wire.journal else None
    receiver = asyncio.create_task(
        _loop(wire, config, enrolled, heartbeat_s, collect, operations, running, None)
    )
    updates = operations.updates if isinstance(operations, _ConnectionOperations) else None

    def busy() -> bool:
        # Waiting for background commands is not work: they go on without this client.
        working = running.keys() - wire.waits
        return bool(working or (wire.journal and wire.journal.detached))

    change = asyncio.create_task(updates.changeover(busy)) if updates else None
    try:
        watched = [task for task in (receiver, flush, change) if task]
        ready, _ = await asyncio.wait(watched, return_when=asyncio.FIRST_COMPLETED)
        for task in ready:
            await task
        await receiver
    finally:
        tasks = [
            job for job in running.values() if not wire.journal or job not in wire.journal.detached
        ]
        tasks.append(receiver)
        tasks += [task for task in (flush, change) if task]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        operations.close_transfers(reconnect=True)
        await operations.sockets.close()
        await operations.relays.close()


async def _loop(
    wire: _Wire,
    config: Configuration,
    enrolled: Enrollment,
    heartbeat_s: int,
    collect: Callable[[tuple[str, ...]], JsonObject],
    operations: SessionOperations,
    running: dict[int, asyncio.Task[None]],
    pending: _OutgoingRenewal | None,
) -> None:
    loop = asyncio.get_running_loop()
    next_report = loop.time() + _REFRESH_SECONDS
    next_status = loop.time()
    quiet = 0
    while True:
        if loop.time() >= next_report:
            await _inventory(wire, enrolled, collect)
            next_report = loop.time() + _REFRESH_SECONDS
        try:
            frame = await wire.receive(heartbeat_s)
        except TimeoutError:
            quiet += 1
            if quiet >= 3:
                raise
            await wire.send(PingFrame(id=0, p=TimestampPayload(ts=int(time() * 1000))))
            continue
        quiet = 0
        if loop.time() >= next_status:
            _status(config, online=True, heartbeat_s=heartbeat_s)
            next_status = loop.time() + heartbeat_s
        if isinstance(frame, PingFrame):
            await wire.send(PongFrame(id=0, re=frame.id, p=frame.p))
        elif isinstance(frame, RevokedFrame):
            raise _Revoked("This device registration has been revoked")
        elif isinstance(frame, RenewFrame):
            if pending is not None:
                raise DeviceError("The gateway sent duplicate renewal requests")
            key = Ed25519PrivateKey.generate()
            request_id = await wire.send(
                RenewCSRFrame(id=0, re=frame.id, p=RenewCSRPayload(csr=make_csr(key)))
            )
            pending = _OutgoingRenewal(request_id, key)
        elif isinstance(frame, RenewedFrame):
            if pending is None or frame.re != pending.request_id:
                raise DeviceError("The returned certificate does not match the renewal request")
            _save_renewal(config, enrolled, frame, pending)
            raise _Reconnect
        elif isinstance(frame, OutboxAckFrame):
            if not wire.journal:
                raise DeviceError("Unexpected journal acknowledgment")
            if wire.sent and frame.re == wire.sent[0] and not wire.sent[1].done():
                wire.sent[1].set_result(frame.p)
        elif isinstance(frame, InvokeFrame):
            if frame.p.op == CANCEL_OP:
                task = running.get(int(frame.p.args.get("invoke", -1)))  # type: ignore[arg-type]
                if task is not None:
                    task.cancel()
                continue
            job = asyncio.create_task(_invoke(wire, operations, frame))
            if wire.journal and _durable(wire, frame):
                wire.journal.detached.add(job)
                job.add_done_callback(wire.journal.detached.discard)
            running[frame.id] = job
            job.add_done_callback(lambda _, key=frame.id: running.pop(key, None))
            if frame.p.op == "background.wait":
                wire.waits.add(frame.id)
                job.add_done_callback(lambda _, key=frame.id: wire.waits.discard(key))
        elif isinstance(frame, CallResultFrame):
            waiting = wire.calls.get(frame.re)
            if waiting is not None and not waiting.done():
                waiting.set_result(frame.p)
        elif isinstance(frame, ErrorFrame):
            print(f"Mantle device update rejected ({frame.p.code.value})", file=sys.stderr)
        elif not isinstance(frame, PongFrame):
            raise DeviceError("The gateway sent a frame outside the device session protocol")


def _durable(wire: _Wire, frame: InvokeFrame) -> bool:
    return bool(
        wire.journal
        and wire.jobs_v1
        and frame.p.lease_epoch > 0
        and frame.p.run_id
        and isinstance(frame.p.args.get("dispatch_id"), str)
        and (
            frame.p.op == "compute.job"
            or (frame.p.op == "shell.exec" and frame.p.args.get("job_step") is True)
        )
    )


async def _invoke(wire: _Wire, operations: SessionOperations, frame: InvokeFrame) -> None:
    """Run one operation and answer with logs and a result; failures become safe errors."""

    journal = wire.journal if _durable(wire, frame) else None
    report: OutboxItem | None = None

    async def emit(level: str, message: str) -> None:
        if job:
            return
        await wire.send(
            LogFrame(
                id=0,
                re=frame.id,
                p=LogPayload(ts=int(time() * 1000), level=level, message=message[:4096]),  # type: ignore[arg-type]
            )
        )

    async def call(tool: str, args: dict[str, object]) -> tuple[bool, str]:
        return await wire.call(frame.id, tool, args)

    try:
        if (
            frame.p.op == "agent.run"
            and frame.p.args.get("duty") is True
            and (
                "duty.v1" not in wire.negotiated
                or not wire.calls_allowed
                or not frame.p.run_id
                or frame.p.lease_epoch < 1
            )
        ):
            raise OperationError("forbidden", "Duty tools were not negotiated")
        if (
            frame.p.op == "agent.run"
            and ("brief" in frame.p.args or "fallback_brief" in frame.p.args)
            and not wire.briefs_allowed
        ):
            raise OperationError("forbidden", "Session briefs were not negotiated")
        if (
            frame.p.op.startswith("files.")
            and (
                frame.p.op in ("files.stat", "files.search")
                or "base_hash" in frame.p.args
                or frame.p.args.get("service") == "files.v2"
            )
            and not wire.files_v2
        ):
            raise OperationError("forbidden", "File service was not negotiated")
        if (
            frame.p.op in ("agent.catalog", "agent.patch")
            or (frame.p.op == "agent.run" and "session_key" in frame.p.args)
        ) and "agents.v1" not in wire.negotiated:
            raise OperationError("forbidden", "Agent features not negotiated")
        if frame.p.op == "agent.patch" and (
            "agent.patch.v1" not in wire.negotiated
            or not frame.p.run_id
            or frame.p.args.get("session_key") != UUID(frame.p.run_id).hex
        ):
            raise OperationError("forbidden", "Patch delivery not negotiated for this session")
        if (
            frame.p.op == "files.write"
            and "chunk_sha256" in frame.p.args
            and "transfer.v1" not in wire.negotiated
        ):
            raise OperationError("forbidden", "Chunk verification was not negotiated")
        if frame.p.op.startswith("transfer.") and "transfer.direct.v1" not in wire.negotiated:
            raise OperationError("forbidden", "Direct copies were not negotiated")
        if frame.p.op.startswith("guest.") and (
            "guest.v1" not in wire.negotiated
            or not frame.p.run_id
            or frame.p.args.get("job_id") != frame.p.run_id
        ):
            raise OperationError("forbidden", "Guest dispatch was not negotiated")
        if frame.p.op.startswith("connector.") and (
            not {"invoke.v1", "connector.stdio.v1"} <= wire.negotiated
            or frame.p.args.get("session") != str(frame.p.run_id).replace("-", "")
        ):
            raise OperationError("forbidden", "Device connector unavailable")
        if frame.p.op == "relay.enroll" and "relay.enroll.v1" not in wire.negotiated:
            raise OperationError("forbidden", "Enrollment forwarding not negotiated")
        if frame.p.op.startswith("relay.") and "relay.v1" not in wire.negotiated:
            raise OperationError("forbidden", "Relay not negotiated")
        if frame.p.op.startswith("proxy.") and (
            "proxy.v1" not in wire.negotiated
            or (frame.p.op.startswith("proxy.ws.") and "proxy.ws.v1" not in wire.negotiated)
        ):
            raise OperationError("forbidden", "Proxy not negotiated")
        if frame.p.op.startswith("remote.") and "remote.v1" not in wire.negotiated:
            raise OperationError("forbidden", "Remote sessions not negotiated")
        if frame.p.op == "compute.job" and (not wire.jobs_v1 or frame.p.lease_epoch < 1):
            raise OperationError("forbidden", "Device jobs require a negotiated lease")
        job = (
            wire.jobs_v1
            and frame.p.lease_epoch > 0
            and (
                frame.p.op == "compute.job"
                or frame.p.op == "shell.exec"
                and frame.p.args.get("job_step") is True
            )
        )
        args = dict(frame.p.args)
        if journal:
            start_report = OutboxItem(
                seq=1,
                run_id=str(frame.p.run_id),
                epoch=frame.p.lease_epoch,
                dispatch_id=str(args.pop("dispatch_id")),
                kind="run.progress",
                payload={"percent": 0},
            )
            await journal.put(start_report)
            report = start_report
        elif "dispatch_id" in args:
            raise OperationError("forbidden", "Offline delivery was not negotiated")
        if job and not journal:
            await wire.send(ProgressFrame(id=0, re=frame.id, p=ProgressPayload(percent=0)))
        data = await operations.run(
            frame.p.op,
            args,
            emit,
            call if frame.p.op == "agent.run" and wire.calls_allowed else None,
        )
        if job and isinstance(data, dict):
            # Device tasks need a status only. Their output is never a prompt.
            data = {k: data[k] for k in ("exit_code", "timed_out", "duration_s") if k in data}
            if not journal:
                await wire.send(ProgressFrame(id=0, re=frame.id, p=ProgressPayload(percent=100)))
        result = ResultPayload(ok=True, data=data)  # type: ignore[arg-type]
    except asyncio.CancelledError:
        result = _failure("state_conflict", "The operation was cancelled")
    except OperationError as refused:
        result = _failure(
            refused.code,
            "Duty operation unavailable"
            if frame.p.op == "agent.run" and frame.p.args.get("duty") is True
            else str(refused),
        )
    except Exception as error:  # noqa: BLE001 - the gateway sees only the type.
        result = _failure("internal_error", f"The operation failed ({type(error).__name__})")
    if journal and report:
        summary = result.data if result.ok and isinstance(result.data, dict) else {}
        try:
            complete = OutboxItem(
                seq=1,
                run_id=report.run_id,
                epoch=report.epoch,
                dispatch_id=report.dispatch_id,
                kind="run.result",
                payload={
                    "exit_code": summary.get("exit_code", -1),
                    "timed_out": summary.get("timed_out", False),
                },
            )
            await journal.put(complete)
        except Exception:
            result = _failure("internal_error", "Could not persist the device result")
    try:
        await wire.send(ResultFrame(id=0, re=frame.id, p=result))
    except (ConnectionClosed, OSError):
        pass


def _failure(code: str, message: str) -> ResultPayload:
    try:
        known = ErrorCode(code)
    except ValueError:
        known = ErrorCode.INTERNAL_ERROR
    return ResultPayload(
        ok=False, error=ErrorPayload(code=known, message=message[:4096] or "Failed")
    )


def _channel_open(parent: int) -> bool:
    """Whether the SSH session that started this process still exists.

    Without a terminal, sshd leaves the command running when the connection drops.
    """
    if os.name == "nt":
        return True
    if os.getppid() != parent:
        return False
    try:
        poll = select.poll()
        poll.register(sys.__stdout__ or 1, 0)
        return not any(event & (select.POLLERR | select.POLLHUP) for _, event in poll.poll(0))
    except (OSError, ValueError):
        return True  # No usable output to ask about; the parent is still there.


@asynccontextmanager
async def _only_client(config: Configuration, wait: bool) -> AsyncIterator[None]:
    """Hold the one-client lock. Behind a relay, wait for it instead of leaving.

    Leaving would close the forward, and a client left over from an earlier channel needs that
    forward to come back. While this process waits, either of the two can serve the device.
    """
    with ExitStack() as held:
        while True:
            try:
                held.enter_context(config.running())
                break
            except AlreadyRunning:
                if not wait:
                    raise
                await asyncio.sleep(2)
        yield


async def run_device(
    config: Configuration,
    *,
    collect: Callable[[tuple[str, ...]], JsonObject] = collect_inventory,
    via_port: int | None = None,
    via_link: UUID | None = None,
    expected_device: UUID | None = None,
) -> None:
    if (via_port is None) != (via_link is None) or (
        via_port is not None and not 1024 <= via_port <= 65535
    ):
        raise DeviceError("A relay requires a link ID and unprivileged port")
    client = asyncio.create_task(_run(config, collect, via_port, via_link, expected_device))
    try:
        if via_port is not None:
            parent = os.getppid()
            while _channel_open(parent):
                done, _ = await asyncio.wait((client,), timeout=2)
                if done:
                    break
            else:
                return
        await client
    finally:
        client.cancel()
        await asyncio.gather(client, return_exceptions=True)


async def _run(
    config: Configuration,
    collect: Callable[[tuple[str, ...]], JsonObject],
    via_port: int | None,
    via_link: UUID | None,
    expected_device: UUID | None,
) -> None:
    delay = 1
    active: UUID | None = None
    journal: Outbox | None = None
    operations: _ConnectionOperations | None = None
    updates = ClientUpdate(config.directory)
    async with _only_client(config, via_port is not None):
        if updates.replaced():
            raise RestartNeeded("A newer client was installed")
        trial = asyncio.get_running_loop().time() + TRIAL_S if updates.on_trial() else None
        from . import sdk

        worker = asyncio.create_task(sdk.keep_worker(config.directory))
        try:
            while True:
                enrolled = config.load()
                if via_link is not None and expected_device != enrolled.device_id:
                    raise DeviceError("The relay targets a different device")
                endpoint = _url(enrolled.device_endpoint, device=True)
                key = config.vault.load(enrolled.key)
                accepted = False
                try:
                    options: dict[str, Any] = {}
                    if via_port is not None:
                        options = {
                            "proxy": None,
                            "host": "127.0.0.1",
                            "port": via_port,
                            "server_hostname": urlsplit(endpoint).hostname,
                        }
                    async with connect(
                        endpoint,
                        **options,
                        ssl=_ssl(config, enrolled, key),
                        compression=None,
                        max_size=MAX_FRAME_BYTES,
                        ping_interval=None,
                        close_timeout=2,
                    ) as socket:
                        wire = _Wire(socket)
                        if operations is None or active != enrolled.device_id:
                            if operations:
                                operations.close_transfers()
                            operations = _ConnectionOperations(config.directory, via_port, updates)
                            active = enrolled.device_id
                        heartbeat, granted = await _welcome(
                            wire,
                            enrolled,
                            key,
                            operations.features() + (("via." + via_link.hex,) if via_link else ()),
                        )
                        wire.negotiated = granted
                        if journal and journal.device != enrolled.device_id:
                            await journal.stop()
                            journal = None
                        if "outbox" in granted:
                            from . import outbox

                            journal = journal or outbox.Outbox(config.directory, enrolled.device_id)
                            wire.journal = journal
                        wire.files_v2 = "files.v2" in granted
                        wire.jobs_v1 = "jobs.v1" in granted
                        wire.calls_allowed = CALL_FEATURE in granted
                        wire.briefs_allowed = wire.calls_allowed and BRIEF_FEATURE in granted
                        accepted = True
                        enrolled = _activate_saved(config, enrolled)
                        delay = 1
                        trial = None
                        await asyncio.to_thread(updates.connected)
                        _status(config, online=True, heartbeat_s=heartbeat)
                        await _session(wire, config, enrolled, heartbeat, collect, operations)
                except _Reconnect:
                    continue
                except ConnectionClosed as closed:
                    code = closed.rcvd.code if closed.rcvd is not None else None
                    if code == CloseCode.CONNECTION_REPLACED:
                        raise DeviceError(
                            "Another connection is already active for this device"
                        ) from None
                    if code == CloseCode.INVALID_IDENTITY:
                        previous = enrolled.previous
                        if not accepted and previous is not None:
                            config.save(
                                enrolled.model_copy(
                                    update={
                                        "key": previous.key,
                                        "certificate_pem": previous.certificate_pem,
                                        "previous": None,
                                    }
                                )
                            )
                            config.vault.delete(enrolled.key)
                            continue
                        raise _Revoked(
                            "The gateway no longer accepts this device registration"
                        ) from None
                except (OSError, TimeoutError, InvalidHandshake):
                    pass
                except ProtocolError:
                    raise DeviceError("The gateway violated the v4 device protocol") from None
                _status(config, online=False)
                if trial is not None and asyncio.get_running_loop().time() > trial:
                    raise NotConnected("The new client could not connect")
                await asyncio.sleep(min(60, delay * random.uniform(0.8, 1.2)))
                delay = min(delay * 2, 60)
        finally:
            worker.cancel()
            if journal:
                await journal.stop()
            if operations:
                operations.close_transfers()
            _status(config, online=False)
