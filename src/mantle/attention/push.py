"""RFC 8291 single-record encryption and RFC 8292 application identification."""

import base64
import hmac
import json
import secrets
from datetime import datetime
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from mantle.core.secrets import KeyRing
from mantle.substrate.channels_protocol import ChannelTarget, decode64


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _point(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )


def _vapid(ring: KeyRing, kid: str) -> ec.EllipticCurvePrivateKey:
    raw = hmac.digest(
        ring.keys_by_id()[kid].get_secret_value(), b"mantle-notification-vapid-v1", "sha256"
    )
    order = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
    return ec.derive_private_key(1 + int.from_bytes(raw) % (order - 1), ec.SECP256R1())


def application_key(ring: KeyRing) -> str:
    return _b64(_point(_vapid(ring, ring.active_id)))


def encrypt(
    payload: bytes, receiver: bytes, auth: bytes, salt: bytes, local: ec.EllipticCurvePrivateKey
) -> bytes:
    remote = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), receiver)
    public = _point(local)
    shared = local.exchange(ec.ECDH(), remote)
    info = b"WebPush: info\x00" + receiver + public
    ikm = HKDF(hashes.SHA256(), 32, auth, info).derive(shared)
    cek = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\x00").derive(ikm)
    return (
        salt
        + (4096).to_bytes(4)
        + bytes([len(public)])
        + public
        + AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    )


def push_request(
    ring: KeyRing, dest: ChannelTarget, now: datetime, site: str, payload: bytes
) -> tuple[dict[str, str], bytes]:
    if not dest.auth or not dest.p256dh or len(payload) > 3993 or not site.startswith("https://"):
        raise ValueError("Unavailable push subscription")
    key = _vapid(ring, dest.vapid_kid.get_secret_value() if dest.vapid_kid else ring.active_id)
    aud = "https://" + str(urlsplit(dest.address.get_secret_value()).hostname)
    data = {"aud": aud, "sub": site, "exp": int(now.timestamp()) + 1800}
    jwt = (
        _b64(b'{"typ":"JWT","alg":"ES256"}')
        + "."
        + _b64(json.dumps(data, separators=(",", ":")).encode())
    )
    r, s = utils.decode_dss_signature(key.sign(jwt.encode(), ec.ECDSA(hashes.SHA256())))
    jwt += "." + _b64(r.to_bytes(32) + s.to_bytes(32))
    headers = {
        "Authorization": f"vapid t={jwt}, k={_b64(_point(key))}",
        "TTL": "300",
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
    }
    data_bytes = encrypt(
        payload,
        decode64(dest.p256dh.get_secret_value()),
        decode64(dest.auth.get_secret_value()),
        secrets.token_bytes(16),
        ec.generate_private_key(ec.SECP256R1()),
    )
    return headers, data_bytes
