"""Small private JSON envelopes under the instance data key, bound to a caller-supplied domain and row."""

import base64
import json
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from mantle.core.protocol import JsonObject
from mantle.core.secrets import KeyRing


class Unavailable(ValueError):
    """No usable key or authenticated envelope."""


def seal(ring: KeyRing | None, value: JsonObject, aad: bytes, max_bytes: int) -> JsonObject | None:
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf8")
    if len(raw) > max_bytes:
        return None
    if ring is None:
        raise Unavailable
    kid = ring.active_id
    nonce = secrets.token_bytes(12)
    cipher = AESGCM(ring.keys_by_id()[kid].get_secret_value())
    payload = cipher.encrypt(nonce, raw, aad)
    return {"kid": kid, "sealed": base64.b64encode(nonce + payload).decode("ascii")}


def unseal(ring: KeyRing | None, envelope: JsonObject, aad: bytes) -> JsonObject:
    if ring is None:
        raise Unavailable
    try:
        key = ring.keys_by_id()[str(envelope["kid"])]
        data = base64.b64decode(str(envelope["sealed"]), validate=True)
        raw = AESGCM(key.get_secret_value()).decrypt(data[:12], data[12:], aad)
        result: JsonObject = json.loads(raw)
        return result
    except (KeyError, InvalidTag, ValueError):
        raise Unavailable from None
