"""B-05 isolated browser grants and live authorization resolution."""

from itertools import count
from uuid import UUID

import pytest
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr

from mantle.auth.fakes import FakeAuth
from mantle.auth.principal import _issue_principal
from mantle.core.fakes import FakeClock
from mantle.core.principal import PrincipalKind
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.fabric.bot_connectors import BotConnectorService
from mantle.gateway import authentication
from mantle.gateway.app import create_app
from mantle.gateway.fakes import FakeReadiness
from mantle.gateway.routes import bot_connectors
from mantle.substrate.bot_connectors_fakes import InMemoryBotConnectorStore
from mantle.substrate.bot_connectors_protocol import BotConnectorNotFound, InvalidBotConnector
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotChanges, BotDraft
from mantle.substrate.connectors_fakes import InMemoryConnectorStore
from mantle.substrate.connectors_protocol import (
    ConnectorDraft,
    ConnectorPatch,
    ConnectorTool,
    ToolPolicy,
)
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.workspaces_fakes import FakeWorkspaceStore
from mantle.substrate.workspaces_protocol import Workspace, WorkspaceBot

USER = TenantContext(UUID(int=94))
OTHER = TenantContext(UUID(int=95), (USER.user_id,))
ROOT = f"user:{USER.user_id}"
DOMAIN = ROOT + "/domain:research"
PROJECT = DOMAIN + "/project:one"
BOT = UUID(int=30)
WORKSPACE = UUID(int=40)
CONNECTOR = UUID(int=50)
PATH = f"/v1/bots/{BOT}/connectors"
BIND = f"{PATH}/{CONNECTOR}"
READ = ToolPolicy(enabled=True, action_class="read")
ASK = ToolPolicy(enabled=True, action_class="external.send", decision="ask")
NOW = FakeClock().now()


class Fixture:
    def __init__(self) -> None:
        events = InMemoryEventLog(FakeClock())
        self.bots = InMemoryBotStore(events)
        self.workspaces = FakeWorkspaceStore({(USER.user_id, BOT)})
        self.connectors = InMemoryConnectorStore(workspaces={USER.user_id: [WORKSPACE]})
        ids = count(100)
        self.service = BotConnectorService(
            InMemoryBotConnectorStore(self.bots, self.connectors, events),
            self.bots,
            self.connectors,
            self.workspaces,
            lambda: UUID(int=next(ids)),
        )

    async def seed(self) -> None:
        await self.bots.create(
            USER,
            BotDraft(BOT, "reader", "Reader", "#123456", sample_template(), projects=(PROJECT,)),
            NOW,
        )
        defaults = tuple(
            Workspace(
                UUID(int=40 + i),
                key,
                ROOT + "/domain:" + key,
                key,
                key,
                i,
                False,
                {},
                1,
                (WorkspaceBot(BOT, primary=True),) if not i else (),
            )
            for i, key in enumerate(("research", "learning", "daily"))
        )
        await self.workspaces.ensure(USER, defaults, NOW)
        tools = tuple(
            ConnectorTool(name=name, description="private tool", input_schema_hash="a" * 64)
            for name in ("read", "send", "disabled", "denied")
        )
        await self.connectors.create(
            USER,
            ConnectorDraft(
                CONNECTOR,
                "Example",
                "https://service.example/mcp",
                "bearer",
                SecretStr("private-bearer"),
                (WORKSPACE,),
                tools,
            ),
            NOW,
        )
        await self.connectors.update(
            USER,
            CONNECTOR,
            ConnectorPatch(
                tool_policy={
                    "read": READ,
                    "send": ASK,
                    "denied": ToolPolicy(enabled=True, action_class="read", decision="deny"),
                }
            ),
            NOW,
            if_version=1,
        )

    async def bind(self, tools: tuple[str, ...] = ()) -> None:
        await self.service.bind(
            USER, BOT, CONNECTOR, connector_version=2, if_grant_id=None, tools=tools
        )


async def test_preview_intersects_grant_policy_and_membership_without_secrets() -> None:
    f = Fixture()
    await f.seed()
    bot = await f.bots.get(USER, BOT)
    assert bot is not None
    spaces = await f.workspaces.list_workspaces(USER)
    assert not await f.service.preview(USER, bot, spaces)
    await f.bind()
    catalog = await f.service.preview(USER, bot, spaces)
    assert {r.tool for r in catalog} == {"read", "send"}
    assert all(r.workspace_id == WORKSPACE and r.connector_id == CONNECTOR for r in catalog)
    assert "private" not in repr(catalog) and "https://" not in repr(catalog)
    assert not await f.service.preview(OTHER, bot, spaces)
    (grant,) = await f.service.list_grants(USER, BOT)
    await f.service.bind(
        USER, BOT, CONNECTOR, connector_version=2, if_grant_id=grant.grant_id, tools=("send",)
    )
    (selected,) = await f.service.preview(USER, bot, spaces)
    assert selected.tool == "send" and selected.decision == "ask"
    await f.workspaces.replace_bots(USER, WORKSPACE, 1, (), NOW)
    assert not await f.service.preview(USER, bot, await f.workspaces.list_workspaces(USER))


async def test_live_selection_is_intersection_with_task_and_current_membership() -> None:
    f = Fixture()
    await f.seed()
    resolve = f.service.resolve
    with pytest.raises(BotConnectorNotFound):
        await resolve(USER, BOT, PROJECT, CONNECTOR, "read")
    await f.bind(("read",))
    bound = await resolve(USER, BOT, PROJECT, CONNECTOR, "read")
    assert bound.action_class == "read"
    for scope in (ROOT, ROOT + "/agent:reader", DOMAIN):
        assert (await resolve(USER, BOT, scope, CONNECTOR, "read")).workspace_id == WORKSPACE
    for scope in (
        PROJECT + "2",
        DOMAIN + "/project:other",
        ROOT + "/domain:daily",
        ROOT + "/agent:b",
        f"user:{OTHER.user_id}",
        f"group:{USER.user_id}",
        "",
    ):
        with pytest.raises(BotConnectorNotFound):
            await resolve(USER, BOT, scope, CONNECTOR, "read")
    with pytest.raises(BotConnectorNotFound):
        await resolve(USER, BOT, PROJECT, CONNECTOR, "send")
    with pytest.raises(BotConnectorNotFound):
        await f.service.recheck(OTHER, bound)
    await f.workspaces.replace_bots(USER, WORKSPACE, 1, (), NOW)
    with pytest.raises(BotConnectorNotFound):
        await f.service.recheck(USER, bound)
    with pytest.raises(InvalidBotConnector):
        await f.service.bind(
            USER, BOT, CONNECTOR, connector_version=2, if_grant_id=bound.grant_id, tools=()
        )
    assert len(await f.service.list_grants(USER, BOT)) == 1
    await f.service.revoke(USER, BOT, CONNECTOR, if_grant_id=bound.grant_id)


@pytest.mark.parametrize(
    "change",
    ["regrant", "rotation", "catalog", "disable", "unassign", "workspace", "pause", "project"],
)
async def test_recheck_rejects_stale_grants_even_if_names_are_unchanged(change: str) -> None:
    f = Fixture()
    await f.seed()
    await f.bind()
    bound = await f.service.resolve(USER, BOT, PROJECT, CONNECTOR, "send")
    assert bound.decision == "ask"
    for name in ("disabled", "denied", "absent"):
        with pytest.raises(BotConnectorNotFound):
            await f.service.resolve(USER, BOT, PROJECT, CONNECTOR, name)
    await f.service.recheck(USER, bound)
    if change == "regrant":
        await f.service.revoke(USER, BOT, CONNECTOR, if_grant_id=bound.grant_id)
        with pytest.raises(BotConnectorNotFound):
            await f.service.recheck(USER, bound)
        await f.bind()
    elif change == "catalog":
        await f.connectors.refresh(USER, CONNECTOR, None, "unreachable", NOW, if_version=2)
    elif change == "workspace":
        await f.workspaces.replace_bots(USER, WORKSPACE, 1, (), NOW)
        await f.workspaces.replace_bots(USER, WORKSPACE, 2, (WorkspaceBot(BOT, True),), NOW)
    elif change in ("pause", "project"):
        changes = BotChanges(status="paused") if change == "pause" else BotChanges(projects=())
        await f.bots.update(USER, BOT, changes, 1, NOW)
    else:
        patch = {
            "rotation": ConnectorPatch(secret=SecretStr("new-bearer")),
            "disable": ConnectorPatch(tool_policy={"send": ToolPolicy()}),
            "unassign": ConnectorPatch(workspaces=()),
        }[change]
        await f.connectors.update(USER, CONNECTOR, patch, NOW, if_version=2)
    with pytest.raises(BotConnectorNotFound):
        await f.service.recheck(USER, bound)


async def test_http_binding_is_owner_only_cas_and_has_no_credential_surface() -> None:
    f = Fixture()
    await f.seed()
    app = create_app(Settings(features=[]), readiness=FakeReadiness())
    app.include_router(bot_connectors.router)
    app.dependency_overrides[bot_connectors._service] = lambda: f.service

    def login(ctx: TenantContext, kind: PrincipalKind = PrincipalKind.SESSION) -> None:
        principal = _issue_principal(kind=kind, user_id=ctx.user_id, session_id=UUID(int=77))
        app.dependency_overrides[authentication.resolve_principal] = FakeAuth(
            principal
        ).resolve_principal

    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        body = {"connector_version": 2, "tools": ["read"]}
        assert (await client.get(PATH)).status_code == 401
        login(USER, PrincipalKind.PAT)
        assert (await client.put(BIND, json=body)).status_code == 401
        login(USER)
        for invalid in (
            {"connector_version": 2},
            dict(body, tools=["read", "read"]),
            dict(body, tools=["disabled"]),
            dict(body, secret="private-bearer"),
        ):
            denied = await client.put(BIND, json=invalid)
            assert denied.status_code == 422
            assert "private-bearer" not in denied.text
        created = await client.put(BIND, json=body)
        assert created.status_code == 200, created.text
        assert created.headers["cache-control"] == "private, no-store"
        assert set(created.json()) == {"grant_id", "tools", "bot_id", "connector_id"}
        old = created.json()["grant_id"]
        assert (await client.put(BIND, json=body)).status_code == 409
        assert (
            await client.put(BIND, json=dict(body, if_grant_id=old, connector_version=1))
        ).status_code == 409
        changed = await client.put(BIND, json=dict(body, if_grant_id=old, tools=[]))
        assert changed.status_code == 200
        current = changed.json()["grant_id"]
        assert current != old and changed.json()["tools"] == []
        listing = await client.get(PATH)
        assert listing.json() == [changed.json()]
        assert all(
            marker not in listing.text
            for marker in ("service.example", "private-bearer", "private tool")
        )
        assert (await client.delete(BIND + "?if_grant_id=" + old)).status_code == 409
        login(OTHER)
        assert (await client.get(PATH)).status_code == 404
        assert (await client.put(BIND, json=body)).status_code == 404
        url = BIND + "?if_grant_id=" + current
        assert (await client.delete(url)).status_code == 404
        login(USER)
        assert (await client.delete(url)).status_code == 204
        assert (await client.get(PATH)).json() == []
