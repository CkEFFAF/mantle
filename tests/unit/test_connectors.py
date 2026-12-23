import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from itertools import count
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient
from mantle_protocol import ResultPayload
from pydantic import SecretBytes, SecretStr

from mantle.auth.fakes import FakeAuth
from mantle.auth.principal import _issue_principal
from mantle.auth.sessions import CSRF_HEADER, SESSION_COOKIE, new_secret
from mantle.core.fakes import FakeClock
from mantle.core.principal import PrincipalKind
from mantle.core.secrets import KeyRing
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.fabric.connector_discovery import DiscoveryRequest, DiscoveryResponse
from mantle.fabric.connector_stdio import DeviceConnectors
from mantle.fabric.connectors import ConnectorCheckFailed, ConnectorService, ToolReview
from mantle.fabric.links import DeviceLinks
from mantle.gateway import authentication
from mantle.gateway.app import create_app
from mantle.gateway.fakes import FakeReadiness
from mantle.gateway.routes import bot_connectors, connectors
from mantle.substrate.auth_protocol import SessionIdentity, SessionRecord
from mantle.substrate.connectors_fakes import InMemoryConnectorStore
from mantle.substrate.connectors_protocol import (
    ConnectorConflict,
    ConnectorCredentialUnavailable,
    ConnectorDraft,
    ConnectorNotFound,
    ConnectorPatch,
    InvalidConnector,
    ToolPolicy,
)
from mantle.substrate.devices_protocol import DeviceRegistry
from mantle.substrate.workspaces_protocol import Workspace

_USER = UUID(int=1)
_OTHER = UUID(int=2)
_CONNECTOR = UUID(int=3)
_WORKSPACE = UUID(int=4)
_OTHER_WORKSPACE = UUID(int=5)
_TENANT = TenantContext(_USER)
_URL = "https://fixture.example.org/tools"
_PATH = "/v1/connectors"
_TOKEN = "fixture-credential"


class OfflineMcp:
    def __init__(self) -> None:
        self.methods: list[str] = []
        self.authorization: list[str | None] = []
        self.status = 200
        self.tools: list[dict[str, object]] = []
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()

    @asynccontextmanager
    async def request(self, request: DiscoveryRequest) -> AsyncIterator[DiscoveryResponse]:
        message = json.loads(request.body)
        method = message["method"]
        self.methods.append(method)
        self.authorization.append(request.headers.get("Authorization"))
        assert request.endpoint.get_secret_value() == _URL
        self.entered.set()
        await self.release.wait()
        result: dict[str, object] = {}
        if method == "initialize":
            result = {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "offline", "version": "1"},
            }
        if method == "tools/list":
            result = {"tools": self.tools}

        async def body() -> AsyncIterator[bytes]:
            if "id" in message:
                yield json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}).encode()

        status = self.status if "id" in message else 202
        yield DiscoveryResponse(status, (("content-type", "application/json"),), body())


def _tool(
    name: str = "list_events", *, required: bool = False, description: str = "Read calendar events"
) -> dict[str, object]:
    schema: dict[str, object] = {"type": "object"}
    if required:
        schema["required"] = ["calendar"]
    return {"name": name, "description": description, "inputSchema": schema}


def _fixture() -> tuple[InMemoryConnectorStore, OfflineMcp, FakeClock, ConnectorService]:
    ids = count(20)
    store = InMemoryConnectorStore(
        lambda: UUID(int=next(ids)), workspaces={_USER: [_WORKSPACE], _OTHER: [_OTHER_WORKSPACE]}
    )
    transport = OfflineMcp()
    transport.tools = [_tool()]
    clock = FakeClock()
    return (
        store,
        transport,
        clock,
        ConnectorService(
            store,
            transport,
            clock,
            list_workspaces=_list_workspaces,
        ),
    )


async def _list_workspaces(ctx: TenantContext) -> list[Workspace]:
    workspace = {_USER: _WORKSPACE, _OTHER: _OTHER_WORKSPACE}.get(ctx.user_id)
    if workspace is None:
        return []
    return [
        Workspace(
            workspace,
            "research",
            f"user:{ctx.user_id}/domain:research",
            "Research",
            "lab",
            0,
            False,
            {},
            1,
        )
    ]


async def test_service_catalog_review_and_refresh() -> None:
    store, transport, clock, service = _fixture()
    item = await service.create(
        _TENANT,
        ConnectorDraft(_CONNECTOR, "Calendar", _URL, "bearer", SecretStr(_TOKEN), (_WORKSPACE,)),
    )
    (tool,) = item.tools
    assert item.tool_policy == {tool.name: ToolPolicy()}
    assert item.checked_at == clock.now() and item.version == 1
    assert transport.methods == ["initialize", "notifications/initialized", "tools/list"]
    assert transport.authorization == [f"Bearer {_TOKEN}"] * 3
    assert _TOKEN not in repr(store.events)
    assert _URL not in repr(store.events)
    allowed = ToolPolicy(enabled=True, action_class="read", decision="ask")
    review = ToolReview(tool.name, tool.input_schema_hash, allowed)
    acknowledge = ConnectorPatch(acknowledge_changes=True)
    for patch, reviews in (
        (ConnectorPatch(), (review,)),
        (acknowledge, (ToolReview(tool.name, "0" * 64, allowed),)),
        (acknowledge, (review, review)),
        (ConnectorPatch(secret=SecretStr("rotated"), acknowledge_changes=True), (review,)),
    ):
        with pytest.raises(InvalidConnector):
            await service.update(_TENANT, item.id, patch, reviews, if_version=1)
    approved = await service.update(_TENANT, item.id, acknowledge, (review,), if_version=1)
    assert approved.tool_policy == {tool.name: allowed}

    result = await service.test(_TENANT, item.id, if_version=approved.version)
    assert result.status == "ok" and result.tool_count == 1
    assert await service.get(_TENANT, item.id) == approved
    transport.status = 401
    failed = await service.refresh(_TENANT, item.id, if_version=approved.version)
    assert failed.status == "auth_required" and failed.tools == approved.tools
    with pytest.raises(InvalidConnector):
        await service.update(_TENANT, item.id, acknowledge, (review,), if_version=failed.version)
    transport.status = 200
    transport.tools = [_tool(required=True), _tool("get_calendar")]
    changed = await service.refresh(_TENANT, item.id, if_version=failed.version)
    assert changed.status == "ok"
    assert all(not policy.enabled for policy in changed.tool_policy.values())
    newest = (await service.changes(_TENANT, item.id))[0]
    assert newest.added == ("get_calendar",) and newest.changed == (tool.name,)
    assert not newest.acknowledged
    assert "tools/call" not in transport.methods


async def test_service_rejects_invalid_drafts_and_remote_credential_echo() -> None:
    store, transport, _, service = _fixture()
    for draft in (
        ConnectorDraft(_CONNECTOR, "Calendar", "http://fixture.example.org/tools"),
        ConnectorDraft(_CONNECTOR, "Calendar", _URL + "?secret=fixture-query"),
        ConnectorDraft(_CONNECTOR, "Calendar", "https://127.0.0.1/mcp"),
        ConnectorDraft(_CONNECTOR, "Calendar", _URL, "bearer"),
        ConnectorDraft(_CONNECTOR, "Calendar", _URL, "bearer", SecretStr("bad\ncredential")),
        ConnectorDraft(_CONNECTOR, "Calendar", _URL, workspaces=(_WORKSPACE, _WORKSPACE)),
    ):
        with pytest.raises(InvalidConnector):
            await service.create(_TENANT, draft)
    assert not transport.methods
    bearer = ConnectorDraft(_CONNECTOR, "Calendar", _URL, "bearer", SecretStr(_TOKEN))
    transport.status = 401
    with pytest.raises(ConnectorCheckFailed, match="auth_required"):
        await service.create(_TENANT, bearer)
    transport.status = 200
    transport.tools = [_tool(description=_TOKEN)]
    with pytest.raises(ConnectorCheckFailed, match="unreachable"):
        await service.create(_TENANT, bearer)
    assert await store.list(_TENANT) == []
    assert not store.events
    transport.tools = [_tool()]
    before = list(transport.methods)
    with pytest.raises(ConnectorNotFound):
        await service.create(
            _TENANT, ConnectorDraft(_CONNECTOR, "Calendar", _URL, workspaces=(_OTHER_WORKSPACE,))
        )
    assert transport.methods == before


async def test_http_connector_workspaces_are_checked_before_discovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, transport, clock, service = _fixture()
    app = _app(clock, service)
    app.dependency_overrides.pop(connectors._service)
    app.state.credential_cipher = object()
    app.state.connector_transport = transport
    db = object()
    list_workspaces = AsyncMock(side_effect=_list_workspaces)
    monkeypatch.setattr(connectors, "identity_database", AsyncMock(return_value=db))
    monkeypatch.setattr(connectors, "PostgresConnectorStore", lambda *_: store)
    monkeypatch.setattr(
        connectors,
        "PostgresWorkspaceStore",
        lambda _: SimpleNamespace(list_workspaces=list_workspaces),
    )
    _as(app, _USER)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        draft = {"name": "Calendar", "url": _URL}
        for workspace in (_OTHER_WORKSPACE, UUID(int=42)):
            response = await client.post(_PATH, json={**draft, "workspaces": [str(workspace)]})
            assert response.status_code == 404
        assert not transport.methods
        assert not store.events
        created = await client.post(_PATH, json={**draft, "workspaces": [str(_WORKSPACE)]})
        assert created.status_code == 201 and created.json()["workspaces"] == [str(_WORKSPACE)]
        assert list_workspaces.await_count == 3
        list_workspaces.assert_awaited_with(_TENANT)
        assert transport.methods == ["initialize", "notifications/initialized", "tools/list"]


async def test_service_rejects_writes_after_refresh_has_lost_its_version() -> None:
    store, transport, _, service = _fixture()
    item = await service.create(_TENANT, ConnectorDraft(_CONNECTOR, "Calendar", _URL))
    transport.entered.clear()
    transport.release.clear()
    refresh = asyncio.create_task(service.refresh(_TENANT, item.id, if_version=item.version))
    try:
        async with asyncio.timeout(5):
            await transport.entered.wait()
        updated = await service.update(
            _TENANT, item.id, ConnectorPatch(name="Renamed"), (), if_version=item.version
        )
    finally:
        transport.release.set()
    with pytest.raises(ConnectorConflict):
        await refresh
    assert await store.get(_TENANT, item.id) == updated


def _app(clock: FakeClock, service: ConnectorService) -> FastAPI:
    ids = count(100)
    app = create_app(Settings(features=[]), readiness=FakeReadiness())
    connectors.configure(app, clock, lambda: UUID(int=next(ids)))
    app.dependency_overrides[connectors._service] = lambda: service
    return app


def _as(app: FastAPI, user: UUID, kind: PrincipalKind = PrincipalKind.SESSION) -> None:
    principal = _issue_principal(kind=kind, user_id=user, session_id=UUID(int=10))
    app.dependency_overrides[authentication.resolve_principal] = FakeAuth(
        principal
    ).resolve_principal


async def test_stdio_routes_discover_only_by_local_reference_and_bound_owner() -> None:
    device = UUID(int=907)
    registry = AsyncMock(spec=DeviceRegistry)
    row = SimpleNamespace(id=device, owner_id=_USER, revoked_at=None)
    registry.get.return_value = row
    links = Mock(spec=DeviceLinks)
    links.connection.return_value = UUID(int=901)
    links.online.return_value = frozenset({"invoke.v1", "connector.stdio.v1"})

    async def discover(*args, before_send, **kwargs):
        await before_send()
        return ResultPayload(ok=True, data=[_tool()])

    links.invoke.side_effect = discover
    clock = FakeClock()
    store = InMemoryConnectorStore(devices={_USER: (device,)})
    peer = OfflineMcp()
    service = ConnectorService(
        store,
        peer,
        clock,
        list_workspaces=_list_workspaces,
        devices=DeviceConnectors(links, registry, lambda: UUID(int=908)),
    )
    app = _app(clock, service)
    new = {
        "name": "Lab",
        "transport": "device_stdio",
        "command_ref": "papers",
        "device_id": str(device),
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        _as(app, _OTHER)
        assert (await client.post(_PATH, json=new)).status_code == 404
        _as(app, _USER)
        for extra in (
            {"url": _URL},
            {"command_ref": "../bin"},
            {"command_ref": "x " * 35},
            {"command_ref": "x" * 65},
            {"device_id": None},
            {"transport": "http"},
            {"secret": _TOKEN},
            {"auth_kind": "bearer"},
            {"command": _TOKEN},
            {"env": {"private": _TOKEN}},
        ):
            response = await client.post(_PATH, json={**new, **extra})
            assert response.status_code == 422 and _TOKEN not in response.text
        assert not links.invoke.called
        created = await client.post(_PATH, json=new)
        assert created.status_code == 201
        item = created.json()
        assert item["command_ref"] == "papers" and item["device_id"] == str(device)
        assert item["url"] is None and item["transport"] == "device_stdio" and "secret" not in item
        assert not item["tool_policy"]["list_events"]["enabled"]
        assert links.invoke.await_args.args[2:] == (
            "connector.open",
            {"command_ref": "papers", "hold": False, "session": UUID(int=908).hex},
        )
        path = _PATH + "/" + item["id"]
        assert (await client.get(path)).json() == item
        bad = await client.patch(path, json={"version": 1, "auth_kind": "bearer", "secret": _TOKEN})
        assert bad.status_code == 422 and _TOKEN not in bad.text
        _as(app, _OTHER)
        assert (await client.get(path)).status_code == 404
        assert (await client.post(path + "/refresh", json={"version": 1})).status_code == 404
        _as(app, _USER)
        row.revoked_at = clock.now()
        assert (await client.post(path + "/test", json={"version": 1})).status_code == 404
        links.invoke.assert_awaited_once()
        row.revoked_at = None
        links.online.return_value = frozenset({"invoke.v1"})
        assert (await client.post(path + "/test", json={"version": 1})).json()[
            "status"
        ] == "unreachable"
        links.invoke.assert_awaited_once()
        links.online.return_value = frozenset({"invoke.v1", "connector.stdio.v1"})
        links.invoke.side_effect = RuntimeError(_TOKEN)
        failed = await client.post(path + "/refresh", json={"version": 1})
        assert failed.json()["status"] == "unreachable" and _TOKEN not in failed.text
        assert not peer.methods


async def test_connector_http_owner_crud_tool_policy_and_stale_versions() -> None:
    _, transport, clock, service = _fixture()
    app = _app(clock, service)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        assert (await client.get(_PATH)).status_code == 401
        _as(app, _USER, PrincipalKind.PAT)
        assert (await client.get(_PATH)).status_code == 401
        _as(app, _USER)
        new = {"name": "Calendar", "url": _URL, "auth_kind": "bearer", "secret": _TOKEN}
        created = await client.post(_PATH, json=new)
        assert created.status_code == 201, created.text
        assert created.headers["cache-control"] == "private, no-store"
        assert _TOKEN not in created.text and "secret" not in created.json()
        item = created.json()
        tool_name = "list_events"
        assert item["suggestions"][tool_name] == {
            "enabled": False,
            "action_class": "read",
            "decision": None,
        }
        assert item["tool_policy"][tool_name]["enabled"] is False
        path = _PATH + "/" + item["id"]
        assert (await client.get(path)).json() == item
        assert (await client.get(_PATH)).json() == {"items": [item]}

        _as(app, _OTHER)
        assert (await client.get(_PATH)).json() == {"items": []}
        previous_calls = list(transport.methods)
        for method, suffix in (
            ("GET", ""),
            ("GET", "/changes"),
            ("POST", "/test"),
            ("POST", "/refresh"),
            ("PATCH", ""),
            ("DELETE", "?version=1"),
        ):
            body = {"version": 1} if method in ("POST", "PATCH") else None
            response = await client.request(method, path + suffix, json=body)
            assert response.status_code == 404 and response.json()["error"]["code"] == "not_found"
        assert transport.methods == previous_calls

        _as(app, _USER)
        review = {
            "name": tool_name,
            "input_schema_hash": item["tools"][0]["input_schema_hash"],
            "policy": {"enabled": True, "action_class": "read"},
        }
        body = {"version": 1, "acknowledge_changes": True, "tool_reviews": [review]}
        updated = await client.patch(path, json=body)
        assert updated.status_code == 200 and updated.json()["tool_policy"][tool_name]["enabled"]
        stale = await client.post(path + "/refresh", json={"version": 1})
        assert stale.status_code == 409 and stale.json()["error"]["details"] == {
            "current_version": 2
        }
        assert transport.methods == previous_calls
        assert (await client.post(path + "/test", json={"version": 2})).json()["status"] == "ok"
        assert (await client.get(path)).json()["version"] == 2
        assert (await client.delete(path, params={"version": 2})).status_code == 204
        assert (await client.get(path)).status_code == 404


async def test_connector_http_validation_and_error_responses_hide_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, transport, clock, service = _fixture()
    app = _app(clock, service)
    _as(app, _USER)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        new = {"name": "Calendar", "url": _URL, "auth_kind": "bearer", "secret": _TOKEN}
        for bad in (
            {**new, _TOKEN: "hidden"},
            {**new, "secret": {"malformed": _TOKEN}},
            {**new, "url": _URL + "?bearer=" + _TOKEN},
        ):
            response = await client.post(_PATH, json=bad)
            assert response.status_code == 422, response.text
            assert _TOKEN not in response.text
        transport.status = 503
        failed = await client.post(_PATH, json=new)
        assert failed.status_code == 502 and _TOKEN not in failed.text
        assert (await client.get(_PATH)).json() == {"items": []}
        transport.status = 200
        created = await client.post(_PATH, json=new)
        path = _PATH + "/" + created.json()["id"]
        review = {
            "name": "list_events",
            "input_schema_hash": "0" * 64,
            "policy": {_TOKEN: "hidden"},
        }
        response = await client.patch(path, json={"version": 1, "tool_reviews": [review]})
        assert response.status_code == 422 and _TOKEN not in response.text
        monkeypatch.setattr(
            store, "credential", AsyncMock(side_effect=ConnectorCredentialUnavailable(_TOKEN))
        )
        response = await client.post(path + "/test", json={"version": 1})
        assert response.status_code == 503 and _TOKEN not in response.text


async def test_connector_unsafe_requests_use_browser_csrf(monkeypatch: pytest.MonkeyPatch) -> None:
    _, transport, clock, service = _fixture()
    app = _app(clock, service)
    app.include_router(bot_connectors.router)
    grant_service = AsyncMock()
    app.dependency_overrides[bot_connectors._service] = lambda: grant_service
    owner_session = UUID(int=7)
    token, token_hash = new_secret()
    csrf, csrf_hash = new_secret()
    now = clock.now()
    record = SessionRecord(
        owner_session,
        _USER,
        token_hash,
        csrf_hash,
        now,
        now,
        now + timedelta(days=1),
        now + timedelta(days=2),
    )
    login = SimpleNamespace(
        active_session=AsyncMock(return_value=SessionIdentity(record, False, True))
    )
    app.state.login_clock = clock
    app.state.secrets = SimpleNamespace(token_hmac_key=KeyRing(SecretBytes(b"k" * 32), {}))
    monkeypatch.setattr(authentication, "identity_database", AsyncMock(return_value=object()))
    monkeypatch.setattr(authentication, "PostgresLoginStore", lambda *_: login)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        client.cookies.set(SESSION_COOKIE, token)
        assert (await client.get(_PATH)).status_code == 200
        grant_path = f"/v1/bots/{UUID(int=9)}/connectors/{_CONNECTOR}"
        selection = {"connector_version": 1, "tools": ["read"]}
        assert (await client.put(grant_path, json=selection)).status_code == 403
        assert (await client.delete(grant_path + f"?if_grant_id={UUID(int=8)}")).status_code == 403
        grant_service.bind.assert_not_awaited()
        grant_service.revoke.assert_not_awaited()
        body = {"name": "Calendar", "url": _URL}
        denied = await client.post(_PATH, json=body)
        assert denied.status_code == 403
        assert not transport.methods
        good = await client.post(_PATH, json=body, headers={CSRF_HEADER: csrf})
        assert good.status_code == 201, good.text
        path = _PATH + "/" + good.json()["id"]
        for method, suffix in (
            ("POST", "/test"),
            ("POST", "/refresh"),
            ("PATCH", ""),
            ("DELETE", "?version=1"),
        ):
            response = await client.request(method, path + suffix, json={"version": 1})
            assert response.status_code == 403
