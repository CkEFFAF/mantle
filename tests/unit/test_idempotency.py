from uuid import UUID

from fastapi import Request
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretBytes
from starlette.responses import Response

from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.gateway.idempotency import (
    IdempotentRequest,
    WriteResponse,
    request_digests,
    request_scope,
)
from mantle.substrate.protocol import UnitOfWork


def _request(path: str, query: str = "", method: str = "POST") -> Request:
    return Request(
        {
            "type": "http",
            "scheme": "http",
            "server": ("mantle.test", 80),
            "client": ("127.0.0.1", 8952),
            "path": path,
            "query_string": query.encode(),
            "method": method,
            "headers": [(b"user-agent", b"test-client")],
            "state": {"client_ip": "127.0.0.1"},
        }
    )


def test_request_digest_binds_prepared_body_and_concrete_target() -> None:
    secret = SecretBytes(b"p" * 32)
    old = SecretBytes(b"q" * 32)
    keys = KeyRing(secret, {"v1": old})
    payload = {"second": 2, "first": "test"}
    reference = request_digests(_request("/v1/items/1", "mode=one"), payload, keys)
    assert reference == request_digests(
        _request("/v1/items/1", "mode=one"), {"first": "test", "second": 2}, keys
    )
    assert reference != request_digests(_request("/v1/items/2", "mode=one"), payload, keys)
    assert reference != request_digests(_request("/v1/items/1", "mode=two"), payload, keys)
    assert reference != request_digests(_request("/v1/items/1", "mode=one", "PATCH"), payload, keys)
    assert reference[1:] == request_digests(
        _request("/v1/items/1", "mode=one"), payload, KeyRing(old, {})
    )


def test_scope_uses_trusted_peer_for_anonymous_and_user_for_authenticated() -> None:
    first = _request("/write")
    second = _request("/write")
    second.state.client_ip = "127.0.0.2"
    assert request_scope(first, None) != request_scope(second, None)
    user = TenantContext(UUID(int=1))
    assert request_scope(first, user) == request_scope(second, user)


async def test_route_dependency_is_opt_in_without_database_for_missing_and_invalid_keys() -> None:
    app = create_app()
    calls = 0

    async def operation(work: UnitOfWork | None) -> WriteResponse:
        assert work is None
        nonlocal calls
        calls += 1
        return WriteResponse(201, {"count": calls})

    @app.post("/opt-in")
    async def opt_in(handler: IdempotentRequest) -> Response:
        return await handler.execute(None, {}, operation)

    @app.post("/ordinary")
    async def ordinary() -> dict[str, bool]:
        return {"ok": True}

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://mantle.test"
    ) as client:
        assert (await client.post("/opt-in")).json() == {"count": 1}
        assert (await client.post("/opt-in")).json() == {"count": 2}
        invalid = await client.post("/opt-in", headers={"Idempotency-Key": "not valid"})
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "validation_failed"
        assert (
            await client.post("/ordinary", headers={"Idempotency-Key": "not valid"})
        ).status_code == 200
