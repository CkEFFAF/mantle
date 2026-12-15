"""Proxied device pages stay on their own origin with a short-lived, bound capability."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import SecretBytes, ValidationError
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from mantle.core.secrets import KeyRing
from mantle.core.settings import Settings
from mantle.gateway.routes.device_proxy import (
    COOKIE,
    InvalidProxyAccess,
    ProxyAccess,
    ProxyHostGuard,
    _forwarded_headers,
    _reply_headers,
    issue,
    verify,
)

KEYS = KeyRing(SecretBytes(bytes(range(32))), {})
NOW = datetime(2026, 12, 14, tzinfo=UTC)
USER, DEVICE, SESSION = (UUID(int=i + 1) for i in range(3))
VIEW = f"/v1/devices/{DEVICE}/proxy/6006/"


def test_the_capability_is_bound_to_device_port_and_ten_minutes() -> None:
    token = issue(KEYS, NOW, ProxyAccess(USER, DEVICE, SESSION, 6006, NOW))
    access = verify(KEYS, NOW + timedelta(minutes=9), token, DEVICE, 6006)
    assert (access.user, access.session, access.expires) == (
        USER,
        SESSION,
        NOW + timedelta(minutes=10),
    )
    for device, port, at in (
        (UUID(int=9), 6006, NOW),
        (DEVICE, 8888, NOW),
        (DEVICE, 6006, NOW + timedelta(minutes=10)),
        (DEVICE, 6006, NOW - timedelta(seconds=1)),
    ):
        with pytest.raises(InvalidProxyAccess):
            verify(KEYS, at, token, device, port)
    cookie = issue(KEYS, NOW, access, cookie=True)
    assert cookie != token
    assert verify(KEYS, NOW, cookie, DEVICE, 6006, cookie=True) == access
    with pytest.raises(InvalidProxyAccess):
        verify(KEYS, NOW, cookie, DEVICE, 6006)
    with pytest.raises(InvalidProxyAccess):
        verify(KEYS, NOW, token, DEVICE, 6006, cookie=True)
    tampered = token[:-2] + ("A" if token[-2] != "A" else "B") + token[-1]
    other = KeyRing(SecretBytes(bytes(reversed(range(32)))), {})
    for bad, keys in ((tampered, KEYS), (token, other), ("", KEYS), ("é" * 10, KEYS)):
        with pytest.raises(InvalidProxyAccess):
            verify(keys, NOW, bad, DEVICE, 6006)
    # A rotated key still verifies views opened before the rotation.
    rotated = KeyRing(other.active, {"old": KEYS.active})
    assert verify(rotated, NOW, token, DEVICE, 6006).user == USER


def _guarded(proxy_host: str | None) -> TestClient:
    async def page(request: object) -> PlainTextResponse:
        return PlainTextResponse("reached")

    inner = Starlette(routes=[Route("/{path:path}", page, methods=["GET", "POST"])])
    return TestClient(ProxyHostGuard(inner, proxy_host), base_url="https://mantle.example")


def test_proxied_views_and_the_instance_never_share_a_hostname() -> None:
    client = _guarded("proxy.mantle.example")
    on_proxy = {"Host": "proxy.mantle.example:443"}
    assert client.get(VIEW + "data/runs", headers=on_proxy).text == "reached"
    assert client.get("/v1/auth/session", headers=on_proxy).status_code == 404
    assert client.get("/", headers={"Host": "PROXY.mantle.example."}).status_code == 404
    assert client.get(VIEW).status_code == 404  # Never on the instance origin.
    for alt in (VIEW.replace(str(DEVICE), DEVICE.hex), VIEW.replace("6006", "+6006")):
        assert client.get(alt).status_code == 404
        assert client.get(alt, headers=on_proxy).status_code == 404
    assert client.get("/v1/health").text == "reached"
    assert client.get(f"/v1/devices/{DEVICE}/proxy-sessions").text == "reached"
    disabled = _guarded(None)
    assert disabled.get(VIEW, headers=on_proxy).status_code == 404
    assert disabled.get("/v1/health").text == "reached"


def test_headers_keep_mantle_cookies_and_forwarding_out() -> None:
    class Fake:
        headers = {
            "Accept": "text/html",
            "Connection": "keep-alive",
            "X-Forwarded-For": "10.0.0.1",
            "Cookie": f"{COOKIE}=secret; _xsrf=abc",
            "Authorization": "token jupyter",
        }
        cookies = {COOKIE: "secret", "_xsrf": "abc"}

    forwarded = _forwarded_headers(Fake())  # type: ignore[arg-type]
    assert forwarded == [
        ["Accept", "text/html"],
        ["Authorization", "token jupyter"],
        ["Cookie", "_xsrf=abc"],
    ]
    reply = _reply_headers(
        [
            ["Content-Type", "text/html"],
            ["Set-Cookie", "evil=1\r\nOther: bad"],
            ["Bad\rHeader", "injection"],
            ["Location", "/login"],
            ["Location", "//other"],
            ["Content-Security-Policy", "default-src *"],
            ["X-Frame-Options", "DENY"],
            ["Set-Cookie", "_xsrf=1; Domain=mantle.example; Path=/; Secure"],
            ["Set-Cookie", f"{COOKIE}=forged; Path=/"],
            ["Transfer-Encoding", "chunked"],
            ["X-Bad", "a\nb"],
            "junk",
        ],
        DEVICE,
        6006,
    )
    assert reply == [
        ("Content-Type", "text/html"),
        ("Location", VIEW + "login"),
        ("Set-Cookie", f"_xsrf=1; Secure; Path={VIEW}"),
    ]


def test_the_proxy_origin_needs_a_hostname_of_its_own() -> None:
    ok = Settings(public_url="https://mantle.example", proxy_origin="https://proxy.mantle.example")
    assert ok.proxy_origin == "https://proxy.mantle.example"
    for origin, office in (
        ("https://mantle.example:8443", None),
        ("https://office.example", "https://office.example"),
        ("http://proxy.mantle.example", None),
    ):
        with pytest.raises(ValidationError):
            Settings(public_url="https://mantle.example", office_url=office, proxy_origin=origin)
    with pytest.raises(ValidationError):
        Settings(proxy_origin="https://proxy.mantle.example")
