import asyncio
import struct
from base64 import b64encode
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import Request

from mantle.core.fakes import FakeClock
from mantle.core.settings import Settings
from mantle.files.office_discovery import InvalidDiscovery, origin
from mantle.files.office_preview import pdf
from mantle.files.office_proof import BadProof, Discovery, Editor
from mantle.gateway.routes import wopi
from mantle.substrate.library_protocol import Invalid

NOW = datetime(2026, 1, 1, tzinfo=UTC)
HOST = "https://editor.example.test"
PUBLIC = "https://app.example.test"


def _keys():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private, b64encode(private.public_key().public_numbers().n.to_bytes(256, "big")).decode()


def test_proof_rotation_url_and_expiration():
    new, n = _keys()
    old, o = _keys()
    doc = Discovery.parse(
        (
            f'<wopi-discovery><proof-key modulus="{n}" exponent="AQAB" '
            f'oldmodulus="{o}" oldexponent="AQAB"/></wopi-discovery>'
        ).encode()
    )
    ticks = 639028224000000000
    url = PUBLIC + "/wopi/files/abc?access_token=random"
    fields = [b"random", url.upper().encode(), struct.pack(">Q", ticks)]
    payload = b"".join(struct.pack(">I", len(x)) + x for x in fields)
    current, previous = [
        b64encode(k.sign(payload, padding.PKCS1v15(), hashes.SHA256())).decode() for k in (new, old)
    ]
    for first, second in ((current, ""), (previous, ""), ("invalid", current)):
        doc.check(NOW, "random", url, str(ticks), first, second)
    for instant, target, stamp, one, two in (
        (NOW, url + "2", str(ticks), current, ""),
        (NOW, url, "x", current, ""),
        (NOW, url, str(ticks), "", previous),
        (NOW + timedelta(minutes=21), url, str(ticks), current, ""),
        (NOW - timedelta(minutes=21), url, str(ticks), current, ""),
    ):
        with pytest.raises(BadProof):
            doc.check(instant, "random", target, stamp, one, two)
    for xml in (
        b"<wopi-discovery/>",
        b'<wopi-discovery><proof-key modulus="x" exponent="x"/></wopi-discovery>',
    ):
        with pytest.raises(InvalidDiscovery):
            Discovery.parse(xml)


def test_distinct_origins_only():
    for url in (PUBLIC, PUBLIC + ":7443", PUBLIC + ".", None):
        with pytest.raises(ValueError):
            Settings(public_url=url, office_url=PUBLIC)
    with pytest.raises(InvalidDiscovery):
        origin("https://bad;host.test")


async def test_cached_discovery_and_isolated_multipart(monkeypatch):
    _, n = _keys()
    calls = []

    async def transport(request):
        calls.append(str(request.url))
        assert "authorization" not in request.headers and "cookie" not in request.headers
        if request.method == "GET":
            assert str(request.url) == HOST + "/hosting/discovery"
            body = f'<wopi-discovery><proof-key modulus="{n}" exponent="AQAB" /></wopi-discovery>'.encode()
            return httpx2.Response(200, stream=httpx2.ByteStream(body))
        assert str(request.url) == "http://office-preview:3000/forms/libreoffice/convert"
        data = await request.aread()
        assert (
            b'filename="source.docx"' in data and b"exportFormFields" in data and b"false" in data
        )
        return httpx2.Response(
            200, headers={"Content-Type": "application/pdf"}, stream=httpx2.ByteStream(b"%PDF-1.7")
        )

    real = httpx2.AsyncClient

    def offline(**opts):
        assert opts["trust_env"] is False and opts["follow_redirects"] is False
        return real(transport=httpx2.MockTransport(transport), **opts)

    monkeypatch.setattr(httpx2, "AsyncClient", offline)
    clock = FakeClock(NOW)
    editor = Editor(HOST, PUBLIC, clock)
    initial = await editor.discovery()
    assert await editor.discovery() is initial
    clock.advance(timedelta(minutes=6))
    assert await editor.discovery() is not initial
    assert await pdf(b"content", "docx") == b"%PDF-1.7"
    with pytest.raises(Invalid):
        await pdf(b"data", "html")
    assert len(calls) == 3


async def test_stalled_upload_releases_office_slot_without_publishing(monkeypatch):
    slots = asyncio.Semaphore(1)
    app = SimpleNamespace(state=SimpleNamespace(office_slots=slots))

    async def stalled():
        assert slots.locked()
        await asyncio.Event().wait()

    request = Request(
        {"type": "http", "app": app, "headers": [(b"x-wopi-override", b"PUT")]}, receive=stalled
    )
    monkeypatch.setattr(wopi, "_UPLOAD_SECONDS", 0.02)
    office = AsyncMock()
    response = await wopi._save(office, request)
    assert response.status_code == 408 and not slots.locked()
    office.stage.assert_not_awaited()
    office.publish.assert_not_awaited()
