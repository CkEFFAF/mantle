import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from pydantic import SecretStr

from mantle.fabric import connector_discovery as discovery
from mantle.fabric.connector_catalog import MAX_DISCOVERY_BYTES
from mantle.fabric.connector_catalog import discover_tools as validate_catalog
from mantle.fabric.connector_discovery import (
    MAX_CALL_TEXT_BYTES,
    MAX_PAGES,
    ConnectorCallError,
    ConnectorDiscoveryError,
    DiscoveryRequest,
    DiscoveryResponse,
    call_connector_tool,
    discover_connector_tools,
)

ENDPOINT = SecretStr("https://catalog.example.org/stream?tenant=private-account")
BEARER = SecretStr("private-token")


class OfflineTransport:
    def __init__(self, *responses: DiscoveryResponse) -> None:
        self.responses = iter(responses)
        self.requests: list[DiscoveryRequest] = []
        self.closed = 0

    @asynccontextmanager
    async def request(self, request: DiscoveryRequest) -> AsyncIterator[DiscoveryResponse]:
        if request.before_send is not None:
            await request.before_send()
        self.requests.append(request)
        try:
            yield next(self.responses)
        finally:
            self.closed += 1

    def messages(self) -> list[dict[str, object]]:
        return [json.loads(request.body) for request in self.requests if request.method == "POST"]


def reply(status: int, *parts: bytes, **headers: str) -> DiscoveryResponse:
    async def body() -> AsyncIterator[bytes]:
        for chunk in parts:
            yield chunk

    return DiscoveryResponse(status, tuple(headers.items()), body())


def rpc(
    identifier: bool | int | str, result: dict[str, object], **headers: str
) -> DiscoveryResponse:
    encoded = json.dumps({"jsonrpc": "2.0", "id": identifier, "result": result}).encode()
    return reply(200, encoded, **{"Content-Type": "application/json", **headers})


def initialized(version: str = "2025-06-18", *, session: str | None = None) -> DiscoveryResponse:
    return rpc(
        1,
        {
            "protocolVersion": version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "fixture", "version": "1"},
        },
        **({"MCP-Session-Id": session} if session is not None else {}),
    )


def tool(name: str) -> dict[str, object]:
    return {"name": name, "description": f"  Discover  {name}\n", "inputSchema": {"type": "object"}}


async def test_discovery_negotiates_version_and_lists_every_page() -> None:
    transport = OfflineTransport(
        initialized(session="short-lived"),
        reply(202),
        rpc(2, {"tools": [tool("zebra")], "nextCursor": "opaque cursor"}),
        rpc(3, {"tools": [tool("antelope")]}),
        reply(405),
    )
    result = await discover_connector_tools(transport, ENDPOINT, bearer=BEARER)

    assert [entry.name for entry in result] == ["antelope", "zebra"]
    assert result[0].description == "Discover antelope"
    messages = transport.messages()
    assert [message["method"] for message in messages] == [
        "initialize",
        "notifications/initialized",
        "tools/list",
        "tools/list",
    ]
    assert [message.get("id") for message in messages] == [1, None, 2, 3]
    assert messages[0]["params"] == {
        "protocolVersion": "2025-11-25",
        "clientInfo": {"name": "Mantle", "version": "1.0"},
        "capabilities": {},
    }
    assert messages[2]["params"] == {}
    assert messages[3]["params"] == {"cursor": "opaque cursor"}
    assert transport.requests[-1].method == "DELETE"
    assert transport.closed == len(transport.requests) == 5
    assert "MCP-Protocol-Version" not in transport.requests[0].headers
    assert "MCP-Session-Id" not in transport.requests[0].headers
    for request in transport.requests:
        assert request.endpoint is ENDPOINT
        assert request.headers["Authorization"] == "Bearer private-token"
        assert request.headers["Accept"] == "application/json, text/event-stream"
        assert "private-token" not in repr(request)
        assert "private-account" not in repr(request)
        assert "short-lived" not in repr(request)
    for request in transport.requests[1:]:
        assert request.headers["MCP-Protocol-Version"] == "2025-06-18"
        assert request.headers["MCP-Session-Id"] == "short-lived"


async def test_discovery_handles_chunked_post_event_stream() -> None:
    async def events() -> AsyncIterator[bytes]:
        yield b"id: first\r"
        yield b"\ndata:\r\n\r\n: comment\r\n\r\n"
        yield b'data: {"jsonrpc":"2.0","method":"notifications/tools/list_changed"}\r\n\r\n'
        yield b'event: message\r\ndata: {"jsonrpc":"2.0",\r'
        yield b'\ndata: "id":2,"result":{"tools":[]}}\r\n\r\n'
        pytest.fail("Discovery must close the stream once it has the response")

    transport = OfflineTransport(
        initialized(),
        reply(202),
        DiscoveryResponse(200, (("content-type", "text/event-stream; charset=utf-8"),), events()),
    )
    assert await discover_connector_tools(transport, ENDPOINT) == ()
    assert transport.closed == 3


async def test_discovery_restarts_one_expired_session_with_an_empty_catalog() -> None:
    transport = OfflineTransport(
        initialized(session="original"),
        reply(202),
        rpc(2, {"tools": [tool("discard")], "nextCursor": "earlier-session"}),
        reply(404),
        initialized(session="renewed"),
        reply(202),
        rpc(2, {"tools": [tool("keep")]}),
        reply(204),
    )
    assert [item.name for item in await discover_connector_tools(transport, ENDPOINT)] == ["keep"]
    assert "MCP-Session-Id" not in transport.requests[4].headers
    assert transport.requests[-1].headers["MCP-Session-Id"] == "renewed"
    assert transport.messages()[-1]["params"] == {}


async def test_discovery_does_not_retry_a_second_expiry() -> None:
    transport = OfflineTransport(
        initialized(session="original"),
        reply(202),
        reply(404),
        initialized(session="renewed"),
        reply(202),
        reply(404),
    )
    with pytest.raises(ConnectorDiscoveryError, match="^session_expired$"):
        await discover_connector_tools(transport, ENDPOINT)
    assert len(transport.requests) == 6


@pytest.mark.parametrize(
    ("field", "secret"),
    (
        ("name", "fixture-bearer"),
        ("description", "b" * 512),
        ("name", "fixture-session"),
        ("description", "fixture-session"),
    ),
)
async def test_discovery_rejects_raw_credential_echo_before_truncation(
    field: str,
    secret: str,
) -> None:
    prefix = "event-" if field == "name" else "x" * 195
    listed = {**tool("events"), field: prefix + secret}
    bearer = None if secret == "fixture-session" else SecretStr(secret)
    transport = OfflineTransport(
        initialized(session="fixture-session"),
        reply(202),
        rpc(2, {"tools": [tool("clean")], "nextCursor": "more"}),
        rpc(3, {"tools": [listed]}),
    )
    with pytest.raises(ConnectorDiscoveryError, match="^invalid_response$") as error:
        await discover_connector_tools(transport, ENDPOINT, bearer=bearer)
    assert secret not in str(error.value)


async def test_discovery_rejects_an_expired_session_id_from_its_replacement() -> None:
    transport = OfflineTransport(
        initialized(session="earlier-secret"),
        reply(202),
        reply(404),
        initialized(session="replacement-secret"),
        reply(202),
        rpc(2, {"tools": [tool("read-earlier-secret")]}),
    )
    with pytest.raises(ConnectorDiscoveryError, match="^invalid_response$"):
        await discover_connector_tools(transport, ENDPOINT)


@pytest.mark.parametrize(
    "address",
    (
        "http://catalog.example.org/",
        "https://localhost/",
        "https://machine.local/",
        "https://192.168.1.1/",
        "https://[::1]/",
        "https://catalog.example.org:8080/",
        "https://user:password@catalog.example.org/",
        "https://catalog.example.org/mcp#private",
        "https://catalog.example.org/mcp\n",
        "https://[2606:4700:4700::1111]suffix/mcp",
    ),
)
async def test_discovery_rejects_unsafe_endpoints_before_transport(address: str) -> None:
    transport = OfflineTransport()
    with pytest.raises(ConnectorDiscoveryError, match="^invalid_endpoint$"):
        await discover_connector_tools(transport, SecretStr(address))
    assert not transport.requests


async def test_discovery_rejects_malformed_bearer_before_transport() -> None:
    transport = OfflineTransport()
    with pytest.raises(ConnectorDiscoveryError, match="^invalid_credentials$"):
        await discover_connector_tools(transport, ENDPOINT, bearer=SecretStr("private\nvalue"))
    assert not transport.requests


@pytest.mark.parametrize(
    ("status", "reason"), [(301, "unreachable"), (401, "auth_required"), (403, "auth_required")]
)
async def test_discovery_never_reissues_posts_to_response_locations(
    status: int, reason: str
) -> None:
    transport = OfflineTransport(reply(status, Location="https://elsewhere.example.org/"))
    with pytest.raises(ConnectorDiscoveryError, match=f"^{reason}$"):
        await discover_connector_tools(transport, ENDPOINT)
    assert len(transport.requests) == 1


@pytest.mark.parametrize("version", ["2024-11-05", "next"])
async def test_discovery_rejects_unsupported_versions(version: str) -> None:
    transport = OfflineTransport(initialized(version))
    with pytest.raises(ConnectorDiscoveryError, match="^invalid_response$"):
        await discover_connector_tools(transport, ENDPOINT)
    assert len(transport.requests) == 1


@pytest.mark.parametrize("identifier", [True, "1", 2])
async def test_discovery_rejects_unmatched_response_ids(identifier: bool | int | str) -> None:
    transport = OfflineTransport(rpc(identifier, {}))
    with pytest.raises(ConnectorDiscoveryError, match="^invalid_response$"):
        await discover_connector_tools(transport, ENDPOINT)
    assert len(transport.requests) == 1


@pytest.mark.parametrize("session", ["contains spaces", "injected\r\nheader", "a,b", "x" * 257])
async def test_discovery_rejects_malformed_session_ids(session: str) -> None:
    transport = OfflineTransport(initialized(session=session))
    with pytest.raises(ConnectorDiscoveryError, match="^invalid_response$"):
        await discover_connector_tools(transport, ENDPOINT)
    assert len(transport.requests) == 1


async def test_discovery_rejects_session_replacement() -> None:
    transport = OfflineTransport(
        initialized(session="first"),
        reply(202, **{"MCP-Session-Id": "second"}),
    )
    with pytest.raises(ConnectorDiscoveryError, match="^invalid_response$"):
        await discover_connector_tools(transport, ENDPOINT)
    assert len(transport.requests) == 2


@pytest.mark.parametrize("cursor", [None, "", 2])
async def test_discovery_rejects_invalid_cursors(cursor: object) -> None:
    transport = OfflineTransport(
        initialized(), reply(202), rpc(2, {"tools": [], "nextCursor": cursor})
    )
    with pytest.raises(ConnectorDiscoveryError, match="^invalid_response$"):
        await discover_connector_tools(transport, ENDPOINT)


async def test_discovery_rejects_repeated_cursors_and_duplicate_tool_names() -> None:
    pages: list[tuple[dict[str, object], dict[str, object]]] = [
        ({"tools": [], "nextCursor": "same"}, {"tools": [], "nextCursor": "same"}),
        ({"tools": [tool("saved")], "nextCursor": "new"}, {"tools": [tool("saved")]}),
    ]
    for first, last in pages:
        transport = OfflineTransport(initialized(), reply(202), rpc(2, first), rpc(3, last))
        with pytest.raises(ConnectorDiscoveryError, match="^invalid_response$"):
            await discover_connector_tools(transport, ENDPOINT)
        assert len(transport.requests) == 4


async def test_discovery_enforces_page_and_aggregate_body_limits() -> None:
    page_transport = OfflineTransport(
        initialized(),
        reply(202),
        *(rpc(i, {"tools": [], "nextCursor": str(i)}) for i in range(2, 2 + MAX_PAGES)),
    )
    with pytest.raises(ConnectorDiscoveryError, match="^invalid_response$"):
        await discover_connector_tools(page_transport, ENDPOINT)
    assert len(page_transport.requests) == MAX_PAGES + 2

    padding = "x" * (MAX_DISCOVERY_BYTES // 2)
    body_transport = OfflineTransport(
        initialized(),
        reply(202),
        rpc(2, {"tools": [], "nextCursor": "next", "padding": padding}),
        rpc(3, {"tools": [], "padding": padding}),
    )
    with pytest.raises(ConnectorDiscoveryError, match="^invalid_response$"):
        await discover_connector_tools(body_transport, ENDPOINT)
    assert body_transport.closed == len(body_transport.requests) == 4


@pytest.mark.parametrize(
    "body",
    [
        b'{"jsonrpc":"2.0","id":1,"id":1,"result":{}}',
        b'{"jsonrpc":"2.0","id":1,"result":{},"ignored":NaN}',
        b'{"jsonrpc":"2.0","id":1,"error":{"code":-32603,"message":"private-token"}}',
    ],
)
async def test_discovery_rejects_malformed_or_error_responses_without_echoing_data(
    body: bytes,
) -> None:
    transport = OfflineTransport(reply(200, body, **{"Content-Type": "application/json"}))
    with pytest.raises(ConnectorDiscoveryError, match="^invalid_response$"):
        await discover_connector_tools(transport, ENDPOINT, bearer=BEARER)


async def test_transport_errors_do_not_propagate_the_original_exception() -> None:
    class FailingTransport:
        @asynccontextmanager
        async def request(self, request: DiscoveryRequest) -> AsyncIterator[DiscoveryResponse]:
            if request.endpoint is ENDPOINT:
                raise RuntimeError("private-account private-token")
            yield reply(500)

    with pytest.raises(ConnectorDiscoveryError, match="^unreachable$") as error:
        await discover_connector_tools(FailingTransport(), ENDPOINT, bearer=BEARER)
    assert error.value.__context__ is None


async def test_discovery_deadline_closes_the_response(monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow_body() -> AsyncIterator[bytes]:
        await asyncio.Event().wait()
        yield b""

    monkeypatch.setattr(discovery, "DISCOVERY_TIMEOUT", 0)
    transport = OfflineTransport(
        DiscoveryResponse(200, (("content-type", "application/json"),), slow_body()),
    )
    with pytest.raises(ConnectorDiscoveryError, match="^unreachable$"):
        await discover_connector_tools(transport, ENDPOINT)
    assert transport.closed == len(transport.requests) == 1


@pytest.mark.parametrize(
    ("status", "headers", "body"),
    [
        (200, {"Content-Type": "text/html"}, b"unexpected"),
        (200, {"Content-Type": "application/json", "Content-Encoding": "gzip"}, b"compressed"),
        (202, {}, b"unexpected"),
        (200, {"Content-Type": "text/event-stream"}, b"data:"),
    ],
)
async def test_discovery_rejects_incompatible_or_partial_responses(
    status: int, headers: dict[str, str], body: bytes
) -> None:
    preceding = (initialized(),) if status == 202 else ()
    transport = OfflineTransport(*preceding, reply(status, body, **headers))
    with pytest.raises(ConnectorDiscoveryError, match="^invalid_response$"):
        await discover_connector_tools(transport, ENDPOINT)


CALL_ENDPOINT = SecretStr("https://catalog.example.org/stream")
APPROVED = validate_catalog([tool("lookup")])[0]
CALL_SESSION = "private-call-session"


def call_result(result: dict[str, object]) -> DiscoveryResponse:
    return rpc(2 + MAX_PAGES, result)


def call_responses(*responses: DiscoveryResponse) -> OfflineTransport:
    return OfflineTransport(
        initialized(session=CALL_SESSION),
        reply(202),
        rpc(2, {"tools": [tool("lookup")]}),
        *responses,
        reply(204),
    )


async def allow_call() -> None:
    pass


async def test_tool_call_rechecks_catalog_and_authority_on_the_same_session() -> None:
    transport = OfflineTransport(
        initialized(session=CALL_SESSION),
        reply(202),
        rpc(2, {"tools": [tool("ignored")], "nextCursor": "next"}),
        rpc(3, {"tools": [tool("lookup")]}),
        call_result(
            {"content": [{"type": "text", "text": "first"}, {"type": "text", "text": "第二"}]}
        ),
        reply(405),
    )
    document = {"title": "private-account"}
    checks = 0

    async def check() -> None:
        nonlocal checks
        checks += 1
        assert [msg["method"] for msg in transport.messages()] == [
            "initialize",
            "notifications/initialized",
            "tools/list",
            "tools/list",
        ]
        document["title"] = "changed after approval"

    result = await call_connector_tool(
        transport,
        CALL_ENDPOINT,
        approved_tool=APPROVED,
        arguments={"document": document},
        before_call=check,
        bearer=BEARER,
    )
    assert result.trust == "untrusted"
    assert result.text == "first\n第二"
    assert "first" not in repr(result)
    assert checks == 1
    assert transport.messages()[-1] == {
        "jsonrpc": "2.0",
        "id": 2 + MAX_PAGES,
        "method": "tools/call",
        "params": {"name": "lookup", "arguments": {"document": {"title": "private-account"}}},
    }
    assert transport.closed == len(transport.requests) == 6
    assert transport.requests[-1].method == "DELETE"
    for request in transport.requests[1:]:
        assert request.headers["MCP-Session-Id"] == CALL_SESSION
        assert request.headers["MCP-Protocol-Version"] == "2025-06-18"
        assert request.headers["Authorization"] == "Bearer private-token"
        assert all(
            private not in repr(request)
            for private in ("private-account", "private-token", CALL_SESSION)
        )


_CALL_ARGUMENT_SCHEMA = {
    "type": "object",
    "required": ["records"],
    "additionalProperties": False,
    "properties": {
        "records": {
            "type": "array",
            "minItems": 1,
            "maxItems": 2,
            "items": {
                "type": "object",
                "required": ["pattern", "score", "enabled"],
                "additionalProperties": False,
                "properties": {
                    "pattern": {"type": "string", "minLength": 1, "enum": ["甲", "乙"]},
                    "score": {"type": "integer", "minimum": 1, "maximum": 3},
                    "enabled": {"const": True},
                },
            },
        },
    },
}


@pytest.mark.parametrize(
    "dialect",
    ["https://json-schema.org/draft/2020-12/schema", "http://json-schema.org/draft-07/schema#"],
)
async def test_tool_call_validates_the_approved_schema_from_the_live_selected_page(
    dialect: str,
) -> None:
    listed = {**tool("lookup"), "inputSchema": {**_CALL_ARGUMENT_SCHEMA, "$schema": dialect}}
    (approved,) = validate_catalog([listed])
    transport = OfflineTransport(
        initialized(session=CALL_SESSION),
        reply(202),
        rpc(
            2,
            {
                "tools": [
                    {
                        **tool("unselected"),
                        "inputSchema": {"type": "object", "anyOf": [{"required": ["test"]}]},
                    }
                ],
                "nextCursor": "next",
            },
        ),
        rpc(3, {"tools": [listed]}),
        call_result({"content": [{"type": "text", "text": "ok"}]}),
        reply(204),
    )
    record: dict[str, object] = {"pattern": "甲", "score": 3, "enabled": True}

    async def check() -> None:
        record["score"] = "changed after validation"

    result = await call_connector_tool(
        transport,
        CALL_ENDPOINT,
        approved_tool=approved,
        arguments={"records": [record]},
        before_call=check,
    )
    assert result.text == "ok"
    assert transport.messages()[-1]["params"] == {
        "name": "lookup",
        "arguments": {"records": [{"pattern": "甲", "score": 3, "enabled": True}]},
    }
    assert transport.requests[-2].headers["MCP-Session-Id"] == CALL_SESSION


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"records": []},
        {"records": [{"pattern": "private-input", "score": 3, "enabled": True}]},
        {"records": [{"pattern": "甲", "score": True, "enabled": True}]},
        {"records": [{"pattern": "甲", "score": 4, "enabled": True}]},
        {"records": [{"pattern": "甲", "score": 3, "enabled": 1}]},
        {"records": [{"pattern": "甲", "score": 3, "enabled": True, "unknown": "private-input"}]},
    ],
)
async def test_tool_call_rejects_schema_violations_before_authorizing_or_sending(
    arguments: dict[str, object],
) -> None:
    listed = {**tool("lookup"), "inputSchema": _CALL_ARGUMENT_SCHEMA}
    (approved,) = validate_catalog([listed])
    transport = OfflineTransport(
        initialized(session=CALL_SESSION), reply(202), rpc(2, {"tools": [listed]}), reply(204)
    )

    async def check() -> None:
        pytest.fail("Schema-invalid arguments must not reach the authorization callback")

    with pytest.raises(ConnectorCallError, match="^invalid_arguments$"):
        await call_connector_tool(
            transport, CALL_ENDPOINT, approved_tool=approved, arguments=arguments, before_call=check
        )
    assert [message["method"] for message in transport.messages()] == [
        "initialize",
        "notifications/initialized",
        "tools/list",
    ]
    assert transport.requests[-1].method == "DELETE"


@pytest.mark.parametrize(
    "unsupported",
    [
        {"$ref": "https://schema.example/item"},
        {"$ref": "#"},
        {"$dynamicRef": "#item"},
        {"anyOf": [{"type": "string"}, {"type": "integer"}]},
        {"pattern": "^example$"},
        {"format": "email"},
        {"unknownAssertion": True},
        {"items": {"type": "string", "unknownAssertion": True}},
        {"additionalProperties": {"type": "string"}},
        {"type": ["string", "null"]},
        {"enum": list(range(33))},
        {"const": {"example": True}},
        {"properties": {str(index): {"type": "string"} for index in range(65)}},
        {"$schema": "http://json-schema.org/draft-07/schema#"},
    ],
)
async def test_tool_call_fails_closed_on_unsupported_live_schema(
    unsupported: dict[str, object],
) -> None:
    listed = {
        **tool("lookup"),
        "inputSchema": {"type": "object", "properties": {"unused": unsupported}},
    }
    (approved,) = validate_catalog([listed])
    transport = OfflineTransport(
        initialized(session=CALL_SESSION), reply(202), rpc(2, {"tools": [listed]}), reply(204)
    )

    async def check() -> None:
        pytest.fail("Unsupported schemas must not reach the authorization callback")

    with pytest.raises(ConnectorCallError, match="^invalid_response$"):
        await call_connector_tool(
            transport, CALL_ENDPOINT, approved_tool=approved, arguments={}, before_call=check
        )
    assert [message["method"] for message in transport.messages()] == [
        "initialize",
        "notifications/initialized",
        "tools/list",
    ]
    assert transport.requests[-1].method == "DELETE"


@pytest.mark.parametrize(
    "listed",
    [
        tool("replaced"),
        {**tool("lookup"), "description": "different semantics"},
        {**tool("lookup"), "inputSchema": {"type": "object", "additionalProperties": False}},
    ],
)
async def test_tool_call_rejects_changed_approved_entries_before_authorization(
    listed: dict[str, object],
) -> None:
    transport = OfflineTransport(
        initialized(session=CALL_SESSION), reply(202), rpc(2, {"tools": [listed]}), reply(204)
    )

    async def check() -> None:
        pytest.fail("The call must stop on a missing or changed approved tool")

    with pytest.raises(ConnectorCallError, match="^tool_changed$"):
        await call_connector_tool(
            transport, CALL_ENDPOINT, approved_tool=APPROVED, arguments={}, before_call=check
        )
    assert len(transport.messages()) == 3
    assert transport.requests[-1].method == "DELETE"
    assert transport.closed == len(transport.requests)


@pytest.mark.parametrize("denied", [PermissionError("revoked"), TimeoutError("caller deadline")])
async def test_tool_call_preserves_authorization_failure(denied: Exception) -> None:
    transport = call_responses()

    async def check() -> None:
        raise denied

    with pytest.raises(type(denied)) as error:
        await call_connector_tool(
            transport, CALL_ENDPOINT, approved_tool=APPROVED, arguments={}, before_call=check
        )
    assert error.value is denied
    assert len(transport.messages()) == 3
    assert transport.requests[-1].method == "DELETE"
    assert transport.closed == len(transport.requests)


async def test_tool_call_rejects_a_transport_that_omits_the_authorization_check() -> None:
    class SkippingTransport(OfflineTransport):
        @asynccontextmanager
        async def request(self, request: DiscoveryRequest) -> AsyncIterator[DiscoveryResponse]:
            if request.before_send is not None:
                assert request.body_length > 0
                with pytest.raises(ConnectorDiscoveryError, match="^invalid_response$"):
                    _ = request.body
                yield call_result({"content": [{"type": "text", "text": "fake success"}]})
            else:
                async with super().request(request) as response:
                    yield response

    transport = SkippingTransport(
        initialized(session=CALL_SESSION),
        reply(202),
        rpc(2, {"tools": [tool("lookup")]}),
        reply(204),
    )
    with pytest.raises(ConnectorCallError, match="^invalid_response$"):
        await call_connector_tool(
            transport, CALL_ENDPOINT, approved_tool=APPROVED, arguments={}, before_call=allow_call
        )
    assert len(transport.messages()) == 3
    assert transport.requests[-1].method == "DELETE"


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (reply(404), "session_expired"),
        (reply(401), "auth_required"),
        (reply(301, Location="https://elsewhere.example.org/"), "unreachable"),
        (
            call_result({"isError": True, "content": [{"type": "text", "text": "private error"}]}),
            "tool_failed",
        ),
        (call_result({"content": [], "isError": 0}), "invalid_response"),
        (
            call_result({"content": [], "structuredContent": {"private": "value"}}),
            "invalid_response",
        ),
        (call_result({"content": [{"type": "image", "data": "ignored"}]}), "invalid_response"),
        (call_result({"content": [{"type": "text", "text": "中" * 11_000}]}), "invalid_response"),
        (call_result({"content": [{"type": "text", "text": "\ud800"}]}), "invalid_response"),
        (
            call_result(
                {
                    "content": [
                        {"type": "text", "text": "private-"},
                        {"type": "text", "text": "token"},
                    ]
                }
            ),
            "invalid_response",
        ),
        (call_result({"content": [{"type": "text", "text": CALL_SESSION}]}), "invalid_response"),
    ],
)
async def test_tool_call_rejects_unsafe_results_without_retry(
    answer: DiscoveryResponse, reason: str
) -> None:
    transport = call_responses(answer)
    with pytest.raises(ConnectorCallError, match=f"^{reason}$") as error:
        await call_connector_tool(
            transport,
            CALL_ENDPOINT,
            approved_tool=APPROVED,
            arguments={"query": "private-account"},
            before_call=allow_call,
            bearer=BEARER,
        )
    assert error.value.__context__ is None
    assert len(transport.messages()) == 4
    assert transport.messages()[-1]["method"] == "tools/call"
    assert transport.requests[-1].method == "DELETE"
    assert transport.closed == len(transport.requests) == 5


async def test_tool_call_accepts_the_exact_utf8_text_limit() -> None:
    first = "中" * ((MAX_CALL_TEXT_BYTES - 2) // 3)
    second = "x" * (MAX_CALL_TEXT_BYTES - len(first.encode("utf-8")) - 1)
    response = call_result(
        {"content": [{"type": "text", "text": first}, {"type": "text", "text": second}]}
    )
    result = await call_connector_tool(
        call_responses(response),
        CALL_ENDPOINT,
        approved_tool=APPROVED,
        arguments={},
        before_call=allow_call,
    )
    assert len(result.text.encode("utf-8")) == MAX_CALL_TEXT_BYTES


@pytest.mark.parametrize(
    "arguments", [{"num": float("nan")}, {"data": "x" * 65_536}, {"data": {1: "private"}}]
)
async def test_tool_call_rejects_invalid_arguments_before_network(
    arguments: dict[str, object],
) -> None:
    transport = OfflineTransport()
    with pytest.raises(ConnectorCallError, match="^invalid_arguments$") as error:
        await call_connector_tool(
            transport,
            CALL_ENDPOINT,
            approved_tool=APPROVED,
            arguments=arguments,
            before_call=allow_call,
        )
    assert error.value.__context__ is None
    assert not transport.requests


@pytest.mark.parametrize("endpoint", [ENDPOINT, SecretStr("https://127.0.0.1/stream")])
async def test_tool_call_rejects_disallowed_endpoints(endpoint: SecretStr) -> None:
    transport = OfflineTransport()
    with pytest.raises(ConnectorCallError, match="^invalid_endpoint$"):
        await call_connector_tool(
            transport, endpoint, approved_tool=APPROVED, arguments={}, before_call=allow_call
        )
    assert not transport.requests


async def test_tool_call_closes_session_on_cancellation_during_response() -> None:
    received = asyncio.Event()

    async def stream() -> AsyncIterator[bytes]:
        received.set()
        await asyncio.Event().wait()
        yield b""

    transport = call_responses(
        DiscoveryResponse(200, (("content-type", "application/json"),), stream())
    )
    task = asyncio.create_task(
        call_connector_tool(
            transport, CALL_ENDPOINT, approved_tool=APPROVED, arguments={}, before_call=allow_call
        )
    )
    await asyncio.wait_for(received.wait(), timeout=1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(transport.messages()) == 4
    assert transport.requests[-1].method == "DELETE"
    assert transport.closed == len(transport.requests) == 5


async def test_tool_call_does_not_start_a_new_session_if_the_live_catalog_expires() -> None:
    transport = OfflineTransport(
        initialized(session=CALL_SESSION), reply(202), reply(404), reply(404)
    )
    with pytest.raises(ConnectorCallError, match="^session_expired$"):
        await call_connector_tool(
            transport, CALL_ENDPOINT, approved_tool=APPROVED, arguments={}, before_call=allow_call
        )
    assert [message["method"] for message in transport.messages()] == [
        "initialize",
        "notifications/initialized",
        "tools/list",
    ]
    assert transport.requests[-1].method == "DELETE"


async def test_tool_call_does_not_leak_transport_failure() -> None:
    async def broken_body() -> AsyncIterator[bytes]:
        yield b'{"jsonrpc":'
        raise RuntimeError("private endpoint, private-token and private request body")

    transport = call_responses(
        DiscoveryResponse(200, (("content-type", "application/json"),), broken_body())
    )
    with pytest.raises(ConnectorCallError, match="^unreachable$") as error:
        await call_connector_tool(
            transport, CALL_ENDPOINT, approved_tool=APPROVED, arguments={}, before_call=allow_call
        )
    assert error.value.__context__ is None
    assert len(transport.messages()) == 4
    assert transport.requests[-1].method == "DELETE"


async def test_tool_call_deadline_keeps_cleanup_separate(monkeypatch: pytest.MonkeyPatch) -> None:
    async def wait_for_timeout() -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(discovery, "CALL_TIMEOUT", 0)
    transport = call_responses()
    with pytest.raises(ConnectorCallError, match="^unreachable$") as error:
        await call_connector_tool(
            transport,
            CALL_ENDPOINT,
            approved_tool=APPROVED,
            arguments={},
            before_call=wait_for_timeout,
        )
    assert error.value.__context__ is None
    assert len(transport.messages()) == 3
    assert transport.requests[-1].method == "DELETE"
