"""Exchange a local Ed25519 proof for a device certificate over the configured gateway."""

import asyncio
import hmac
import ipaddress
import secrets
import ssl
from base64 import b64encode
from datetime import UTC, datetime
from pathlib import Path
from time import time
from typing import TYPE_CHECKING
from urllib.parse import urlsplit
from uuid import UUID

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding
from mantle_protocol import VERSION as DEVICE_PROTOCOL
from mantle_protocol import inventory_digest
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import VERSION
from .errors import DeviceError
from .inventory import JsonObject
from .storage import Configuration, Enrollment

if TYPE_CHECKING:
    from cryptography import x509


class IssuedDevice(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, defer_build=True)
    device_id: UUID
    certificate_pem: str = Field(max_length=8192)
    ca_pem: str = Field(max_length=8192)
    device_endpoint: str = Field(max_length=2048)


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _url(value: str, *, device: bool) -> str:
    if len(value) > 2048 or any(
        char.isspace() or ord(char) < 32 or char in "\\?#" for char in value
    ):
        raise DeviceError("Use a valid HTTPS gateway or WSS device address")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise DeviceError("Use a valid HTTPS gateway or WSS device address") from None
    host = parsed.hostname
    if host is None or parsed.username is not None or port == 0:
        raise DeviceError("Use a valid HTTPS gateway or WSS device address")
    if device:
        if parsed.scheme != "wss" or parsed.path != "/device/v4":
            raise DeviceError("The gateway did not provide a WSS v4 device address")
    elif parsed.path not in ("", "/") or (
        parsed.scheme != "https" and not (parsed.scheme == "http" and _loopback(host))
    ):
        raise DeviceError("Use an HTTPS gateway origin or a loopback HTTP origin")
    return value.rstrip("/")


def make_csr(key: Ed25519PrivateKey) -> str:
    from cryptography import x509
    from cryptography.x509.oid import NameOID

    request = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Mantle device")]))
        .sign(key, None)
    )
    return request.public_bytes(Encoding.PEM).decode("ascii")


def verify_certificate(
    certificate: str, authority: str, device_id: UUID, signer: Ed25519PrivateKey
) -> "x509.Certificate":
    from cryptography import x509
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    now = datetime.fromtimestamp(time(), UTC)
    try:
        ca = x509.load_pem_x509_certificate(authority.encode("ascii"))
        leaf = x509.load_pem_x509_certificate(certificate.encode("ascii"))
        ca.verify_directly_issued_by(ca)
        leaf.verify_directly_issued_by(ca)
        subject = leaf.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
        public_key = leaf.public_key()
        usage = leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        if (
            not isinstance(public_key, Ed25519PublicKey)
            or not hmac.compare_digest(
                public_key.public_bytes_raw(), signer.public_key().public_bytes_raw()
            )
            or len(subject) != 1
            or subject[0].value != str(device_id)
            or ExtendedKeyUsageOID.CLIENT_AUTH not in usage
            or not leaf.not_valid_before_utc <= now < leaf.not_valid_after_utc
            or not ca.not_valid_before_utc <= now < ca.not_valid_after_utc
        ):
            raise ValueError
    except (ValueError, InvalidSignature, UnsupportedAlgorithm, x509.ExtensionNotFound):
        raise DeviceError("The gateway returned an invalid device certificate") from None
    return leaf


def tls_context(ca_path: Path | None) -> ssl.SSLContext:
    try:
        return ssl.create_default_context(cafile=ca_path)
    except (ssl.SSLError, OSError):
        raise DeviceError("The configured HTTPS trust certificate could not be loaded") from None


async def enroll(
    config: Configuration,
    server: str,
    token: str,
    *,
    name: str | None,
    inventory: JsonObject,
    excluded: tuple[str, ...],
    tls_ca: Path | None,
    via: UUID | None = None,
    via_port: int | None = None,
) -> Enrollment:
    import httpx

    origin = _url(server, device=False)
    if (via is None) != (via_port is None) or (
        via_port is not None
        and (not origin.startswith("https://") or not 1024 <= via_port <= 65535)
    ):
        raise DeviceError("Relay enrollment requires HTTPS, a jump device and a local port")
    try:
        inventory_digest(inventory, excluded)
    except ValueError:
        raise DeviceError("The collected inventory exceeds the enrollment limits") from None
    key = Ed25519PrivateKey.generate()
    public = b64encode(key.public_key().public_bytes_raw()).decode("ascii")
    request = {
        "token": token,
        "name": name,
        "public_key": public,
        "csr": make_csr(key),
        "inventory": inventory,
        "excluded": excluded,
        "client_version": VERSION,
        "protocol_versions": [DEVICE_PROTOCOL],
    }
    headers = {"Idempotency-Key": secrets.token_hex(16)}
    destination = origin
    extensions = {}
    if via and via_port:
        # Change only the TCP destination. TLS authenticates the original gateway,
        # and virtual hosting uses the original HTTPS authority, including its port.
        address = httpx.URL(origin)
        destination = f"https://127.0.0.1:{via_port}"
        headers["Host"] = address.netloc.decode("ascii")
        extensions["sni_hostname"] = address.raw_host.decode("ascii")
        request["via"] = str(via)
    async with httpx.AsyncClient(
        base_url=destination,
        verify=tls_context(tls_ca),
        follow_redirects=False,
        timeout=10,
        trust_env=False,
    ) as client:
        for attempt in range(2):
            try:
                response = await client.post(
                    "/v1/devices/enroll", json=request, headers=headers, extensions=extensions
                )
                break
            except httpx.TransportError:
                if attempt:
                    raise DeviceError(
                        "The Mantle enrollment gateway could not be reached"
                    ) from None
                await asyncio.sleep(0.2)
    if response.status_code != 201:
        raise DeviceError(f"The Mantle gateway rejected enrollment (HTTP {response.status_code})")
    try:
        issued = IssuedDevice.model_validate_json(response.content)
    except ValidationError:
        raise DeviceError("The Mantle gateway returned an invalid enrollment reply") from None
    endpoint = _url(issued.device_endpoint, device=True)
    verify_certificate(issued.certificate_pem, issued.ca_pem, issued.device_id, key)
    reference = config.vault.store(key)
    enrolled = Enrollment(
        device_id=issued.device_id,
        server=origin,
        device_endpoint=endpoint,
        certificate_pem=issued.certificate_pem,
        ca_pem=issued.ca_pem,
        key=reference,
        excluded=excluded,
        tls_ca_file=tls_ca,
    )
    try:
        config.save(enrolled)
    except BaseException:
        config.vault.delete(reference)
        raise
    return enrolled
