"""Device-to-device copies that never pass through the gateway (m23 §4).

One device opens a short-lived TLS port on its private addresses. The gateway hands the other
device those addresses, the certificate fingerprint and a single-use token. The dialling device
prefers the local network over an overlay such as ZeroTier. The receiver stages the bytes in the
same place as a relayed copy, so the gateway can finish or resume an interrupted copy either way.
"""

import asyncio
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import socket
import ssl
import tempfile
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from cryptography.x509.oid import NameOID

from .errors import OperationError
from .files import CHUNK, MAX_TRANSFER, DeviceFiles

BLOCK = 8 * CHUNK
RECEIPT_CHUNKS = 56
"""Hashes that fit in one 4,096-character log message."""
RECEIPT_EVERY_S = 1.0
WAIT_S = 30.0
DIAL_S = 4.0
STALL_S = 30.0
MAX_OPEN = 8
MAX_PEERS = 16
_OVERLAY = re.compile(r"(?i)^(zt|tailscale|utun|wg)|zerotier|tailscale|wireguard")
_VIRTUAL = re.compile(
    r"(?i)^(docker|br-|veth|virbr|vmnet|cni|flannel|cali|lxc|podman|kube)"
    r"|vethernet|virtualbox|vmware|hyper-v|wsl|loopback"
)
_CGNAT = ipaddress.ip_network("100.64.0.0/10")

type Emit = Callable[[str, str], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class Address:
    host: str
    prefix: int
    kind: str
    """``lan`` or ``overlay``."""


def private_address(host: str) -> ipaddress.IPv4Address | None:
    try:
        address = ipaddress.IPv4Address(host)
    except ValueError:
        return None
    if address.is_loopback or address.is_link_local or address.is_unspecified:
        return None
    return address if address.is_private or address in _CGNAT else None


def local_addresses() -> list[Address]:
    import psutil

    found = []
    for name, entries in psutil.net_if_addrs().items():
        if _VIRTUAL.search(name):
            continue
        for entry in entries:
            if entry.family != socket.AF_INET or not entry.netmask:
                continue
            address = private_address(entry.address)
            if address is None:
                continue
            prefix = ipaddress.IPv4Network(f"0.0.0.0/{entry.netmask}").prefixlen
            overlay = bool(_OVERLAY.search(name)) or address in _CGNAT
            found.append(Address(entry.address, prefix, "overlay" if overlay else "lan"))
    return found[:MAX_OPEN]


def _certificate(directory: Path) -> tuple[ssl.SSLContext, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "mantle-transfer")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=2))
        .sign(key, hashes.SHA256())
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    with tempfile.TemporaryDirectory(dir=directory, prefix=".transfer-tls-") as folder:
        file = Path(folder) / "endpoint.pem"
        file.write_bytes(
            key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
            + certificate.public_bytes(Encoding.PEM)
        )
        context.load_cert_chain(file)
    return context, hashlib.sha256(certificate.public_bytes(Encoding.DER)).hexdigest()


type Stream = tuple[asyncio.StreamReader, asyncio.StreamWriter]


async def _hang_up(writer: asyncio.StreamWriter) -> None:
    writer.close()
    with suppress(OSError, ssl.SSLError, TimeoutError):
        await asyncio.wait_for(writer.wait_closed(), 2)


@dataclass(slots=True)
class _Endpoint:
    token: str
    servers: list[asyncio.Server]
    peer: asyncio.Future[Stream]
    expiry: asyncio.TimerHandle | None = None

    async def accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        # The dialler probes several addresses and sends the token on one of them only.
        try:
            line = await asyncio.wait_for(reader.readline(), DIAL_S + 5)
        except (OSError, ValueError, TimeoutError):
            line = b""
        offered = line.strip()
        if (
            self.peer.done()
            or not line.endswith(b"\n")
            or not hmac.compare_digest(offered, self.token.encode())
        ):
            await _hang_up(writer)
            return
        self.peer.set_result((reader, writer))

    def close(self) -> None:
        if self.expiry is not None:
            self.expiry.cancel()
        for server in self.servers:
            server.close()
        if not self.peer.done():
            self.peer.cancel()


@dataclass(slots=True)
class DirectCopies:
    files: DeviceFiles
    addresses: Callable[[], list[Address]] = local_addresses
    _open: dict[str, _Endpoint] = field(default_factory=dict)

    async def run(self, op: str, args: dict[str, Any], emit: Emit) -> object:
        if op == "transfer.open":
            return await self.open()
        if op not in ("transfer.serve", "transfer.dial"):
            raise OperationError("not_found", f"This device does not offer {op}")
        role, offset, size = args.get("role"), args.get("offset"), args.get("size")
        if (
            role not in ("send", "receive")
            or type(offset) is not int
            or type(size) is not int
            or not 0 <= offset < size <= MAX_TRANSFER
            or offset % CHUNK
            or not isinstance(args.get("version"), str)
        ):
            raise OperationError("validation_failed", "Invalid direct copy")
        if op == "transfer.serve":
            stream = await self._serve(args.get("ticket"))
        else:
            stream, route = await self._dial(args)
            if stream is not None:
                # Only this side knows which of the addresses answered.
                await emit("info", json.dumps({"route": route}))
        if stream is None:
            return {"status": "unreachable"}
        reader, writer = stream
        try:
            if role == "send":
                await self._send(reader, writer, args, offset, size)
            else:
                await self._receive(reader, writer, args, offset, size, emit)
        except (OSError, EOFError, TimeoutError, ssl.SSLError):
            return {"status": "interrupted"}
        finally:
            await _hang_up(writer)
        return {"status": "done"}

    async def open(self) -> dict[str, object]:
        if len(self._open) >= MAX_OPEN:
            raise OperationError("rate_limited", "Too many direct copies are waiting")
        addresses = self.addresses()
        if not addresses:
            return {"peers": []}
        context, fingerprint = await asyncio.to_thread(_certificate, self.files.directory)
        loop = asyncio.get_running_loop()
        ticket = secrets.token_hex(16)
        endpoint = _Endpoint(secrets.token_urlsafe(32), [], loop.create_future())
        peers = []
        for address in addresses:
            try:
                server = await asyncio.start_server(
                    endpoint.accept,
                    address.host,
                    0,
                    ssl=context,
                    ssl_handshake_timeout=DIAL_S + 1,
                    limit=BLOCK,
                    backlog=8,
                )
            except OSError:
                continue
            endpoint.servers.append(server)
            peers.append(
                {
                    "host": address.host,
                    "port": server.sockets[0].getsockname()[1],
                    "prefix": address.prefix,
                    "kind": address.kind,
                }
            )

        def expire() -> None:
            if self._open.pop(ticket, None) is not None:
                endpoint.close()

        self._open[ticket] = endpoint
        endpoint.expiry = loop.call_later(WAIT_S, expire)
        return {
            "ticket": ticket,
            "token": endpoint.token,
            "fingerprint": fingerprint,
            "peers": peers,
        }

    def close(self) -> None:
        for endpoint in self._open.values():
            endpoint.close()
        self._open.clear()

    async def _serve(self, ticket: object) -> Stream | None:
        endpoint = self._open.pop(ticket, None) if isinstance(ticket, str) else None
        if endpoint is None:
            return None
        try:
            return await asyncio.wait_for(endpoint.peer, WAIT_S)
        except TimeoutError:
            return None
        finally:
            endpoint.close()

    def _ranked(self, raw: object) -> list[tuple[int, str, int]]:
        """Same subnet first, then other private addresses, then overlays."""
        if not isinstance(raw, list) or len(raw) > MAX_PEERS:
            raise OperationError("validation_failed", "Invalid peer addresses")
        mine = self.addresses()
        ranked = []
        for peer in raw:
            host = peer.get("host") if isinstance(peer, dict) else None
            port = peer.get("port") if isinstance(peer, dict) else None
            address = private_address(host) if isinstance(host, str) else None
            if address is None or type(port) is not int or not 1024 <= port <= 65535:
                raise OperationError("validation_failed", "Invalid peer address")
            kinds = {
                own.kind
                for own in mine
                if address in ipaddress.IPv4Network(f"{own.host}/{own.prefix}", strict=False)
            }
            if peer.get("kind") == "overlay" or kinds == {"overlay"}:
                rank = 2
            else:
                rank = 0 if "lan" in kinds else 1
            ranked.append((rank, str(address), port))
        return sorted(ranked)

    async def _dial(self, args: dict[str, Any]) -> tuple[Stream | None, str]:
        fingerprint, token = args.get("fingerprint"), args.get("token")
        if (
            not isinstance(fingerprint, str)
            or not re.fullmatch("[0-9a-f]{64}", fingerprint)
            or not isinstance(token, str)
            or not re.fullmatch("[A-Za-z0-9_-]{32,64}", token)
        ):
            raise OperationError("validation_failed", "Invalid direct endpoint")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        # The endpoint's certificate is self-signed; its fingerprint comes from the gateway.
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE

        async def probe(host: str, port: int) -> Stream | None:
            try:
                reader, writer = await asyncio.open_connection(
                    host, port, ssl=context, ssl_handshake_timeout=DIAL_S, limit=BLOCK
                )
            except (OSError, ssl.SSLError, TimeoutError):
                return None
            shown = writer.get_extra_info("ssl_object").getpeercert(binary_form=True) or b""
            if hmac.compare_digest(hashlib.sha256(shown).hexdigest(), fingerprint):
                return reader, writer
            await _hang_up(writer)
            return None

        ranked = self._ranked(args.get("peers"))
        probes = [asyncio.create_task(probe(host, port)) for _, host, port in ranked]
        deadline = asyncio.get_running_loop().time() + DIAL_S
        chosen: Stream | None = None
        route = "lan"
        try:
            for (rank, _, _), task in zip(ranked, probes, strict=True):
                left = max(0.0, deadline - asyncio.get_running_loop().time())
                await asyncio.wait((task,), timeout=left)
                if task.done() and (stream := task.result()) is not None:
                    chosen, route = stream, "overlay" if rank == 2 else "lan"
                    break
            if chosen is not None:
                chosen[1].write(token.encode() + b"\n")
                await chosen[1].drain()
        except (OSError, ssl.SSLError):
            chosen = None
        finally:
            for task in probes:
                task.cancel()
            for stream in await asyncio.gather(*probes, return_exceptions=True):
                if isinstance(stream, tuple) and stream is not chosen:
                    await _hang_up(stream[1])
        return chosen, route

    async def _send(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        args: dict[str, Any],
        offset: int,
        size: int,
    ) -> None:
        def ahead(start: int) -> "asyncio.Task[bytes] | None":
            if start >= size:
                return None
            return asyncio.create_task(
                asyncio.to_thread(self.files.block, args, start, min(BLOCK, size - start))
            )

        block = ahead(offset)
        try:
            while block is not None:
                data = await block
                offset += len(data)
                block = ahead(offset)
                writer.write(data)
                await asyncio.wait_for(writer.drain(), STALL_S)
        finally:
            if block is not None:
                block.cancel()
                await asyncio.gather(block, return_exceptions=True)
        # The receiver answers once the last byte is on its disk.
        if await asyncio.wait_for(reader.readexactly(1), STALL_S * 2) != b"\x06":
            raise EOFError

    async def _receive(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        args: dict[str, Any],
        offset: int,
        size: int,
        emit: Emit,
    ) -> None:
        loop = asyncio.get_running_loop()

        def ahead(start: int) -> "asyncio.Task[bytes] | None":
            if start >= size:
                return None
            return asyncio.create_task(
                asyncio.wait_for(reader.readexactly(min(BLOCK, size - start)), STALL_S)
            )

        first, landed, reported = offset, list[str](), loop.time()

        async def report() -> None:
            nonlocal first, reported
            if landed:
                await asyncio.to_thread(self.files.flush, args)
                await emit("info", json.dumps({"offset": first, "sha256": landed}))
                first += len(landed) * CHUNK
                landed.clear()
                reported = loop.time()

        block = ahead(offset)
        try:
            while block is not None:
                data = await block
                start, offset = offset, offset + len(data)
                block = ahead(offset)
                landed += await asyncio.to_thread(self.files.receive, args, start, data)
                if (
                    len(landed) + BLOCK // CHUNK > RECEIPT_CHUNKS
                    or loop.time() - reported >= RECEIPT_EVERY_S
                ):
                    await report()
        finally:
            if block is not None:
                block.cancel()
                await asyncio.gather(block, return_exceptions=True)
            # Whatever reached the disk still counts when the connection drops.
            await report()
        writer.write(b"\x06")
        await writer.drain()
