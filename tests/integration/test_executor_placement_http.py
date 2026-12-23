"""Local agent changes cannot silently bypass the user's device placement."""

from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from httpx2 import ASGITransport, AsyncClient
from test_device_access_store import ALICE, BOB, BOT, LAPTOP, NOW
from test_device_access_store import access_db as access_db

from mantle.auth.fakes import FakeAuth
from mantle.auth.principal import _issue_principal
from mantle.core.fakes import FakeClock
from mantle.core.principal import PrincipalKind
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway import authentication
from mantle.gateway.app import create_app
from mantle.gateway.fakes import FakeReadiness
from mantle.gateway.routes import bots
from mantle.substrate.database import Database


@pytest.mark.integration
async def test_local_agent_placement_requires_step_up_and_keeps_selected_device(
    access_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = UUID(int=4591)
    async with access_db.tenant_transaction(ALICE) as conn:
        await conn.execute(
            """
            INSERT INTO public.devices (
                id, owner_kind, owner_id, name, labels, projects, inventory, inventory_hash,
                excluded, public_key, cert_serial, cert_expires_at, enrolled_at,
                last_inventory_at, protocol_version, client_version
            )
            SELECT $1, owner_kind, owner_id, 'Other host', labels, projects, inventory,
                inventory_hash, excluded, $2, 'f04', cert_expires_at, enrolled_at,
                last_inventory_at, protocol_version, client_version
            FROM public.devices WHERE id = $3
            """,
            other,
            b"p" * 32,
            LAPTOP,
        )
    app = create_app(Settings(features=frozenset({"m1", "m2", "m5"})), readiness=FakeReadiness())
    app.state.bot_clock = app.state.login_clock = FakeClock(NOW)
    app.state.bot_ids = lambda: UUID(int=4592)
    monkeypatch.setattr(bots, "identity_database", AsyncMock(return_value=access_db))

    def session(ctx: TenantContext, stepped: bool) -> None:
        user = _issue_principal(
            kind=PrincipalKind.SESSION,
            user_id=ctx.user_id,
            session_id=UUID(int=4593),
            step_up_at=NOW if stepped else None,
        )
        app.dependency_overrides[authentication.resolve_principal] = FakeAuth(
            user
        ).resolve_principal

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        session(ALICE, False)
        local = {
            "kind": "local_agent",
            "device_id": str(LAPTOP),
            "cwd": "/project",
            "agent": "codex",
            "fallback": "wait",
        }
        body = {"template": "research", "name": "Desk", "slug": "desk", "executor": local}
        legacy = {
            "version": 1,
            "runtime": {
                "kind": "acp",
                "device_id": str(LAPTOP),
                "cwd": "/project",
                "agent": "codex",
            },
        }
        path = f"/v1/bots/{BOT}"
        assert (await http.post("/v1/bots", json=body)).status_code == 401
        assert (await http.patch(path, json=legacy)).status_code == 401
        session(BOB, True)
        assert (await http.post("/v1/bots", json=body)).status_code == 404
        assert (await http.patch(path, json=legacy)).status_code == 404
        session(ALICE, True)
        made = await http.post("/v1/bots", json=body)
        assert made.status_code == 201
        assert made.json()["home_device"] == str(LAPTOP)
        configured = await http.patch(path, json=legacy)
        assert configured.status_code == 200
        assert configured.json()["home_device"] == str(LAPTOP)
        version = configured.json()["version"]
        other_agent = {**local, "device_id": str(other)}
        assert (
            await http.patch(path, json={"version": version, "executor": other_agent})
        ).status_code == 422
        placement = {"version": version, "home_device": None, "allowed_devices": []}
        assert (await http.put(path + "/placement", json=placement)).status_code == 422
        denied = {**placement, "home_device": str(LAPTOP), "allowed_devices": [str(other)]}
        assert (await http.put(path + "/placement", json=denied)).status_code == 422
        both = {**placement, "allowed_devices": [str(LAPTOP), str(other)]}
        enabled = await http.put(path + "/placement", json=both)
        assert enabled.status_code == 200
        moved = await http.patch(
            path, json={"version": enabled.json()["version"], "executor": other_agent}
        )
        assert moved.status_code == 200
        assert moved.json()["executor"] == other_agent
        assert moved.json()["home_device"] is None
        assert moved.json()["allowed_devices"] == both["allowed_devices"]

        # Name, devices, executor and mode in one change; leaving the device takes one step too.
        version = moved.json()["version"]
        away = {"version": version, "placement": {"home_device": None, "allowed_devices": []}}
        assert (await http.patch(path, json=away)).status_code == 422
        gone = {**away, "placement": {"home_device": str(UUID(int=1)), "allowed_devices": []}}
        assert (await http.patch(path, json=gone)).status_code == 404
        home = {"home_device": str(LAPTOP), "allowed_devices": []}
        mode = {"preset": "custom", "rules": [{"class": "files.write", "decision": "allow"}]}
        change = {"version": version, "executor": local, "placement": home, "permission_mode": mode}
        session(ALICE, False)
        assert (await http.patch(path, json=change)).status_code == 401
        del change["executor"], change["placement"]
        assert (await http.patch(path, json=change)).status_code == 401
        session(ALICE, True)
        change |= {"executor": local, "placement": home}
        back = await http.patch(path, json=change)
        assert back.status_code == 200, back.text
        assert (back.json()["home_device"], back.json()["allowed_devices"]) == (str(LAPTOP), [])
        assert back.json()["permission_mode"]["rules"][0]["decision"] == "allow"
        free = {
            "version": back.json()["version"],
            "executor": {"kind": "native"},
            "placement": away["placement"],
        }
        assert (await http.patch(path, json=free)).json()["home_device"] is None
        app.state.bot_ids = lambda: UUID(int=4594)
        limited = {**body, "slug": "limited", "executor": None, "placement": both}
        limited["placement"] = {"home_device": str(other), "allowed_devices": [str(other)]}
        session(ALICE, False)
        assert (await http.post("/v1/bots", json=limited)).status_code == 401
        session(ALICE, True)
        made = await http.post("/v1/bots", json=limited)
        assert made.status_code == 201, made.text
        assert made.json()["allowed_devices"] == [str(other)]
        assert made.json()["home_device"] == str(other)
