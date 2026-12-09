from ipaddress import ip_network
from unittest.mock import Mock

import pytest
import uvicorn
from fastapi import Request
from httpx2 import ASGITransport, AsyncClient
from pydantic import ValidationError

from mantle.core.settings import Settings
from mantle.gateway import app as app_module
from mantle.gateway.app import create_app
from mantle.gateway.fakes import FakeReadiness
from mantle.gateway.proxy import resolve_client_ip

_PROXIES = (ip_network("10.0.0.0/24"), ip_network("2001:db8:1::/48"))


@pytest.mark.parametrize(
    ("peer", "forwarded", "expected"),
    [
        ("198.51.100.7", [b"192.0.2.40"], "198.51.100.7"),
        ("10.0.0.2", [], "10.0.0.2"),
        ("10.0.0.2", [b"192.0.2.40, 198.51.100.7, 10.0.0.3"], "198.51.100.7"),
        ("10.0.0.2", [b"junk, 198.51.100.7", b"10.0.0.3"], "198.51.100.7"),
        ("10.0.0.2", [b"198.51.100.7, invalid, 10.0.0.3"], "10.0.0.2"),
        ("10.0.0.2", [b"198.51.100.7, , 10.0.0.3"], "10.0.0.2"),
        ("10.0.0.2", [b"198.51.100.7, fe80::1%eth0"], "10.0.0.2"),
        ("10.0.0.2", [b"10.0.0.4, 10.0.0.3"], "10.0.0.2"),
        ("2001:db8:1::2", [b" 2001:DB8:2:0::1 , 2001:DB8:1::3"], "2001:db8:2::1"),
        ("::ffff:10.0.0.2", [b"::ffff:198.51.100.7"], "198.51.100.7"),
        ("unix-socket", [b"198.51.100.7"], None),
    ],
)
def test_resolve_client_ip(peer: str, forwarded: list[bytes], expected: str | None) -> None:
    headers = [(b"X-Forwarded-For", value) for value in forwarded]
    assert resolve_client_ip((peer, 123), headers, _PROXIES) == expected


def test_trusted_networks_are_an_explicit_json_array(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MANTLE_TRUSTED_PROXIES", raising=False)
    assert Settings().trusted_proxies == ()
    monkeypatch.setenv("MANTLE_TRUSTED_PROXIES", '["10.0.0.0/24", "2001:db8:1::/48"]')
    assert Settings().trusted_proxies == _PROXIES
    monkeypatch.setenv("MANTLE_TRUSTED_PROXIES", '["*"]')
    with pytest.raises(ValidationError):
        Settings()


def test_gateway_entrypoint_disables_uvicorn_forwarded_header_rewriting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = Mock()
    monkeypatch.setattr(uvicorn, "run", run)
    monkeypatch.setenv("MANTLE_METRICS_BIND", "")
    app_module.main()
    assert run.call_args.kwargs["proxy_headers"] is False


@pytest.mark.parametrize(
    ("peer", "expected"),
    [("198.51.100.7", "198.51.100.7"), ("10.0.0.2", "192.0.2.40")],
)
async def test_gateway_records_effective_client_in_request_state(peer: str, expected: str) -> None:
    app = create_app(Settings(trusted_proxies=_PROXIES), readiness=FakeReadiness())

    @app.get("/test-client-ip")
    async def request_client(request: Request) -> dict[str, str | None]:
        return {"client_ip": request.state.client_ip}

    transport = ASGITransport(app=app, client=(peer, 123))
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/test-client-ip", headers={"X-Forwarded-For": "192.0.2.40"})
        assert response.status_code == 200
        assert response.json() == {"client_ip": expected}
