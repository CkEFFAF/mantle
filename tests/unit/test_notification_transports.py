"""Transport contracts without sending any user data over the network."""

import base64
import hmac
import json
import socket
from datetime import UTC, datetime
from uuid import UUID

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretBytes, ValidationError

from mantle.attention.delivery import DeliveryFailure, Dispatcher, Rejected, post
from mantle.attention.push import application_key
from mantle.core.secrets import KeyRing
from mantle.substrate.channels_protocol import Channel, NewChannel, Outgoing, Schedule, decode64

NOW = datetime(2026, 1, 2, tzinfo=UTC)
KEYS = KeyRing(SecretBytes(b"x" * 32), {})
SITE = "https://app.example.org"
HOST = "relay.example.org"
URL = "https://" + HOST
TOKEN = "example-key-for-test"
CODE = "01234567"


def outgoing(kind, address, **fields):
    draft = NewChannel.model_validate(
        dict(kind=kind, name="Lab", destination=dict(address=address, **fields))
    )
    assert address not in repr(draft)
    assert address not in draft.model_dump_json()
    row = Channel(
        id=UUID(int=8),
        version=1,
        kind=kind,
        name=draft.name,
        minimum=draft.minimum,
        enabled=False,
        verified_at=None,
        requested_at=NOW,
        last_attempt=None,
        last_result=None,
    )
    return Outgoing(row, draft.destination, code=CODE)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org",
        "https://example.org:9123",
        "https://x@example.org",
        "https://example.org/#f",
        "https://example.org\\@x/a",
        "https://example.org\n",
    ],
)
def test_reject_unsafe_webhook(url):
    with pytest.raises(ValidationError):
        outgoing("webhook", url, token=TOKEN)


async def test_mixed_dns_answers(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(None, ("8.8.8.8", 443)), (None, ("127.0.0.1", 443))],
    )
    with pytest.raises(Rejected):
        await post(URL, {}, b"")
    with pytest.raises(ValidationError):
        outgoing("telegram", "-12", token="123456:" + TOKEN)
    with pytest.raises(ValidationError):
        outgoing("email", "a@example.org", vapid_kid="extra")


async def test_private_messages_and_signatures():
    calls = []
    results = [
        (200, b'{"ok":true}'),
        (200, b'{"status":"ok","retcode":0}'),
        (200, b'{"status":"failed","retcode":1}'),
        (204, b""),
        (302, b""),
    ]

    async def capture(url, headers, body):
        calls.append((url, headers, body))
        return results.pop(0)

    inbox = []

    async def mail(address, text):
        inbox.append((address, text))

    d = Dispatcher(KEYS, SITE, HOST, mail, transport=capture)
    await d.send(outgoing("email", "lab@example.org"), NOW, "verification")
    assert inbox[0][0] == "lab@example.org" and CODE in inbox[0][1]
    await d.send(outgoing("telegram", "77777", token="123456:" + TOKEN), NOW, "verification")
    url, _, body = calls.pop()
    assert url.endswith("/sendMessage") and json.loads(body)["chat_id"] == "77777"
    qq = outgoing("qq", URL + "/send_private_msg", recipient="1234567", token=TOKEN)
    await d.send(qq, NOW, "qq")
    _, headers, body = calls.pop()
    assert headers["Authorization"] == "Bearer " + TOKEN
    assert json.loads(body)["user_id"] == 1234567 and json.loads(body)["auto_escape"]
    with pytest.raises(DeliveryFailure):
        await d.send(qq, NOW, "qq")
    with pytest.raises(Rejected):
        await d.send(outgoing("webhook", SITE, token=TOKEN), NOW, "x")
    hook = outgoing("webhook", URL, token=TOKEN)
    await d.send(hook, NOW, "handle")
    _, headers, body = calls.pop()
    assert headers["Idempotency-Key"] == "handle" and json.loads(body)["delivery"] == "handle"
    assert (
        headers["X-Mantle-Signature"]
        == "sha256=" + hmac.digest(TOKEN.encode(), body, "sha256").hex()
    )
    with pytest.raises(Rejected):
        await d.send(hook, NOW, "handle")


async def test_push_receiver_decrypts_and_checks_application():
    remote = ec.generate_private_key(ec.SECP256R1())
    receiver = remote.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    auth = b"a" * 16

    def encoded(x):
        return base64.urlsafe_b64encode(x).decode().rstrip("=")

    item = outgoing(
        "web_push",
        "https://fcm.googleapis.com/fixture",
        auth=encoded(auth),
        p256dh=encoded(receiver),
    )
    captured = []

    async def capture(url, headers, body):
        captured.append((headers, body))
        return (201, b"")

    await Dispatcher(KEYS, SITE, "", None, transport=capture).send(item, NOW, "push")
    headers, body = captured.pop()
    assert headers["Content-Encoding"] == "aes128gcm" and body[16:21] == b"\0\0\x10\0\x41"
    jwt, public = headers["Authorization"].removeprefix("vapid t=").split(", k=")
    assert public == application_key(KEYS)
    head, payload, sig = jwt.split(".")
    raw = decode64(sig)
    key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), decode64(public))
    key.verify(
        utils.encode_dss_signature(int.from_bytes(raw[:32]), int.from_bytes(raw[32:])),
        (head + "." + payload).encode(),
        ec.ECDSA(hashes.SHA256()),
    )
    assert json.loads(decode64(payload))["aud"] == "https://fcm.googleapis.com"
    sender = body[21:86]
    shared = remote.exchange(
        ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender)
    )

    def extract(salt, secret, info):
        return hmac.digest(hmac.digest(salt, secret, "sha256"), info + b"\1", "sha256")

    master = extract(auth, shared, b"WebPush: info\0" + receiver + sender)
    cek = extract(body[:16], master, b"Content-Encoding: aes128gcm\0")[:16]
    nonce = extract(body[:16], master, b"Content-Encoding: nonce\0")[:12]
    plain = AESGCM(cek).decrypt(nonce, body[86:], None)
    assert plain[-1:] == b"\2" and CODE in json.loads(plain[:-1])["text"]


def test_digest_clock():
    plan = Schedule(zone="America/New_York", hour=2, away_hours=6)
    assert plan.next(datetime(2026, 3, 8, 5, tzinfo=UTC)) == datetime(2026, 3, 8, 7, tzinfo=UTC)
    fall = plan.model_copy(update={"hour": 1})
    assert fall.next(datetime(2026, 11, 1, 4, tzinfo=UTC)) == datetime(2026, 11, 1, 6, tzinfo=UTC)
