"""The device overview and settings summary over HTTP (spec 0014 §2.4)."""

import asyncio
import json
from collections.abc import Iterator
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from mantle_protocol import ErrorCode as ProtocolError
from mantle_protocol import ErrorPayload, ResultPayload
from pydantic import SecretStr
from test_device_links import _seed
from test_device_store import DEVICE, OTHER, OWNER
from test_device_store import registry_db as registry_db

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.grants import GrantOperation
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.gateway.client_updates import ClientRelease, ClientUpdates
from mantle.substrate.agents import PostgresAgentStore
from mantle.substrate.agents_protocol import Adapter
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database
from mantle.substrate.devices_protocol import DeviceLink
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.shares import PostgresSharingStore
from mantle.substrate.shares_protocol import GrantChanges, Invitation

PASSWORD = "synthetic cherry sky and sandy fields"
OVERVIEW = "/v1/devices/overview"
SUMMARY = "/v1/settings/summary"
PULSE = "/v1/devices/pulse"


@pytest.fixture
def extra(migrated_database: DatabaseUrls, registry_db: Database) -> Iterator[None]:
    yield
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute("DELETE FROM public.experiments WHERE owner_id = %s", (OWNER.user_id,))
        conn.execute("DELETE FROM public.usage_limits WHERE owner_id = %s", (OWNER.user_id,))


@pytest.mark.integration
async def test_overview_and_summary(
    migrated_database: DatabaseUrls, registry_db: Database, extra: None, tmp_path: Path
) -> None:
    origin = "https://mantle.example.test"
    clock = FakeClock(SystemClock().now())
    secrets = tmp_path / "secrets"
    store, _, _ = await _seed(registry_db, secrets, clock)
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=2,
            secrets_dir=secrets,
            features=frozenset({"m1", "m2", "m6"}),
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    app.state.device_clock = clock
    transport = ASGITransport(app=app, client=("192.0.2.116", 12345))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(base_url=origin, transport=transport) as owner,
        AsyncClient(base_url=origin, transport=transport) as guest,
        asyncio.timeout(40),
    ):
        while (db := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        for path in (OVERVIEW, SUMMARY, PULSE, "/v1/devices/agent-quotas"):
            assert (await owner.get(path)).status_code == 401
        auth = PostgresAuthStore(db)

        async def login(client: AsyncClient, ctx: TenantContext) -> dict[str, str]:
            user = await auth.user_by_id(ctx.user_id)
            assert user is not None
            digest = await app.state.password_hasher.hash_new(
                PASSWORD, username=user.username, email=user.email
            )
            await auth.update_user(user.id, {"password_hash": digest})
            reply = await client.post(
                "/v1/auth/login", json={"login": user.username, "password": PASSWORD}
            )
            assert reply.status_code == 200
            return {CSRF_HEADER: reply.json()["csrf_token"], "Origin": origin}

        token = await login(owner, OWNER)
        theirs = await login(guest, OTHER)

        async def changed(client: AsyncClient, tag: str) -> tuple[bool, dict, str]:
            reply = await client.get(OVERVIEW, headers={"If-None-Match": tag})
            if reply.status_code == 304:
                assert reply.content == b"" and reply.headers["ETag"] == tag
                return False, {}, tag
            assert reply.status_code == 200
            return True, reply.json(), reply.headers["ETag"]

        _, body, tag = await changed(owner, "")
        (card,) = body["items"]
        assert card["device"]["id"] == str(DEVICE) and card["health"] == "offline"
        assert card["route"]["path"] == [] and card["inventory_summary"]["gpus"] == []
        assert "public_key" not in json.dumps(body) and "inventory_hash" not in json.dumps(body)
        assert (await changed(owner, tag))[0] is False
        # Another account sees nothing of it.
        assert (await guest.get(OVERVIEW)).json() == {"items": []}

        # Activity is the owner's alone.
        activity = f"/v1/devices/{DEVICE}/activity"
        assert card["current_job"] is None
        found = await owner.get(activity)
        assert found.json()["items"] == [] and found.headers["Cache-Control"] == "no-store"
        assert (await guest.get(activity)).status_code == 404
        async with AsyncClient(base_url=origin, transport=transport) as nobody:
            assert (await nobody.get(activity)).status_code == 401
        async with registry_db.tenant_transaction(OWNER) as conn:
            await conn.execute(
                """
                INSERT INTO public.experiments (id, owner_kind, owner_id, project, name, status,
                    config, summary, tags, device_id, created_at, updated_at, last_seen_at)
                VALUES ($1, 'user', $2, 'p', 'edge-pool', 'running', '{}', '{}', '{}', $3, $4, $4,
                        $4)
                """,
                UUID(int=1564),
                OWNER.user_id,
                DEVICE,
                clock.now(),
            )
        came, body, tag = await changed(owner, tag)
        assert came and body["items"][0]["current_job"]["title"] == "edge-pool"
        assert (await owner.get(activity)).json()["items"][0]["state"] == "running"

        identity = await store.identity(DEVICE)
        assert identity is not None
        link = DeviceLink(DEVICE, UUID(int=1561), identity.registration.serial)
        assert await store.change_link(link, "attach", clock.now())
        came, body, tag = await changed(owner, tag)
        assert came and body["items"][0]["health"] == "online"

        # The sidebar's view: an older client is online but cannot say how busy it is.
        (now_card,) = (await owner.get(PULSE)).json()["items"]
        assert now_card["health"] == "online" and now_card["job"] == "edge-pool"
        assert now_card["measured"] is False and now_card["load"] is None
        assert (await guest.get(PULSE)).json() == {"items": []}
        asked = []

        async def status(owner_id: UUID, device_id: UUID, op: str, args: dict, **_: object):
            asked.append((owner_id, device_id, op))
            gpu = {"index": 0, "name": "RTX 3090", "util_pct": 97, "mem_used_mb": 5, "extra": 1}
            return ResultPayload(ok=True, data={"cpu_pct": 12, "gpus": [gpu]})

        class Links:
            invoke = staticmethod(status)

            def online(self, owner_id: UUID, device_id: UUID) -> frozenset[str]:
                return frozenset({"system.status.v1"})

        app.state.device_links = Links()
        for _ in range(2):  # The second read is within the fresh window.
            (now_card,) = (await owner.get(PULSE)).json()["items"]
        assert now_card["measured"] and now_card["load"]["cpu_pct"] == 12
        assert now_card["load"]["gpus"][0]["util_pct"] == 97 and "extra" not in str(now_card)
        assert asked == [(OWNER.user_id, DEVICE, "system.status")]

        # Plan usage of the agents installed there: the owner's only, and explained when missing.
        quotas = "/v1/devices/agent-quotas"
        assert (await guest.get(quotas)).json() == {"items": []}
        assert (await owner.get(quotas)).json() == {"items": []}
        installs = PostgresAgentStore(registry_db)
        await installs.refresh(
            OWNER,
            DEVICE,
            [
                Adapter(UUID(int=1570 + n), name, tier, None, "ok", there, clock.now())
                for n, (name, tier, there) in enumerate(
                    [("claude", "acp", True), ("codex", "acp", False), ("vim", "terminal", True)]
                )
            ],
            clock.now(),
        )
        (plan,) = (await owner.get(quotas)).json()["items"]
        assert (plan["agent"], plan["trouble"], plan["windows"]) == ("claude", "old_client", [])

        async def report(owner_id: UUID, device_id: UUID, op: str, args: dict, **_: object):
            assert (owner_id, device_id, op, args) == (
                OWNER.user_id,
                DEVICE,
                "agent.quota",
                {"agent": "claude"},
            )
            meter = {"label": "5-hour limit", "window": "PT5H", "usedPercent": 94.4}
            pools = [{"label": "Plan", "meters": [meter], "email": "x@example.com"}]
            return ResultPayload(ok=True, data={"supported": True, "pools": pools})

        class QuotaLinks(Links):
            invoke = staticmethod(report)

            def online(self, owner_id: UUID, device_id: UUID) -> frozenset[str]:
                return frozenset({"agent.quota.v1"})

        # Its models, for the bot's settings: the same rules.
        models = f"/v1/devices/{DEVICE}/agents/claude/models"
        assert (await guest.get(models)).status_code == 404
        assert (await owner.get(models.replace("claude", "vim"))).status_code == 404
        assert (await owner.get(models.replace("claude", "Bad%20one"))).status_code == 422
        assert (await owner.get(models)).json()["trouble"] == "old_client"
        async with AsyncClient(base_url=origin, transport=transport) as nobody:
            assert (await nobody.get(models)).status_code == 401

        async def offered(owner_id: UUID, device_id: UUID, op: str, args: dict, **_: object):
            assert (op, args) == ("agent.models", {"agent": "claude"})
            rows = [{"id": "opus", "name": "Opus", "efforts": [{"id": "max", "name": "Max"}]}]
            data = {"supported": True, "models": rows, "current": "opus", "effort": "max"}
            return ResultPayload(ok=True, data=data)

        class ModelLinks(Links):
            invoke = staticmethod(offered)

            def online(self, owner_id: UUID, device_id: UUID) -> frozenset[str]:
                return frozenset({"agent.models.v1"})

        app.state.device_links = ModelLinks()
        listed = await owner.get(models)
        assert listed.headers["Cache-Control"] == "no-store"
        body = listed.json()
        assert (body["current"], body["trouble"], body["pending"]) == ("opus", None, False)
        assert body["models"][0]["efforts"] == [{"id": "max", "name": "Max", "about": ""}]

        app.state.device_links, app.state.agent_quotas = QuotaLinks(), None
        found = await owner.get(quotas, params={"device_id": str(DEVICE)})
        assert found.headers["Cache-Control"] == "no-store" and "example.com" not in found.text
        (plan,) = found.json()["items"]
        assert plan["windows"][0]["minutes"] == 300 and plan["windows"][0]["used_percent"] == 94.4
        assert plan["trouble"] is None and plan["read_at"] and plan["pending"] is False
        other = await owner.get(quotas, params={"device_id": str(UUID(int=9))})
        assert other.json() == {"items": []}
        assert (await guest.get(quotas)).json() == {"items": []}

        # The client itself: its version, the switch for automatic updates, and updating it now.
        client_at = f"/v1/devices/{DEVICE}/client"
        async with AsyncClient(base_url=origin, transport=transport) as nobody:
            assert (await nobody.get(client_at)).status_code == 401
        release = ClientRelease(version="9.0.0", manifest="bQ==", signature="cw==", wheels=())
        links_now: Any = QuotaLinks()
        app.state.client_updates = ClientUpdates(links_now, clock, lambda: DEVICE, release)
        now_card = (await owner.get(client_at)).json()
        assert (now_card["state"], now_card["latest"]) == ("manual", "9.0.0")
        assert (await owner.post(client_at + "/update", headers=token)).status_code == 409
        said: dict[str, Any] = {"version": "0.3.3", "auto": True}

        async def client(owner_id: UUID, device_id: UUID, op: str, args: dict, **_: object):
            assert (owner_id, device_id) == (OWNER.user_id, DEVICE)
            if op == "client.update":
                if "failed" in said:
                    error = ErrorPayload(code=ProtocolError.STATE_CONFLICT, message="no")
                    return ResultPayload(ok=False, error=error)
                assert args["asked"] is True and args["version"] == "9.0.0"
                said["waiting"] = "9.0.0"
            said.update(args if op == "client.status" else {})
            return ResultPayload(ok=True, data=said)

        links_now.invoke = client
        links_now.online = lambda who, _: (
            frozenset({"client.update.v1"}) if who == OWNER.user_id else None
        )
        found = await owner.get(client_at)
        assert found.headers["Cache-Control"] == "no-store"
        assert (found.json()["state"], found.json()["auto"]) == ("available", True)
        off = await owner.patch(client_at, json={"auto": False}, headers=token)
        assert off.status_code == 200 and off.json()["auto"] is False
        assert (await owner.patch(client_at, json={}, headers=token)).status_code == 422
        said["failed"] = {"version": "9.0.0", "reason": "needs", "needs": "httpx 9", "at": 1}
        now_card = (await owner.post(client_at + "/update", headers=token)).json()
        assert (now_card["state"], now_card["failed"]["needs"]) == ("available", "httpx 9")
        del said["failed"]
        now_card = (await owner.post(client_at + "/update", headers=token)).json()
        assert now_card["state"] == "waiting" and now_card["version"] == "0.3.3"
        for reply in (
            await guest.get(client_at),
            await guest.patch(client_at, json={"auto": True}, headers=theirs),
            await guest.post(client_at + "/update", headers=theirs),
        ):
            assert reply.status_code == 404
        links_now.online = lambda *_: None
        assert (await owner.get(client_at)).json()["state"] == "offline"
        assert (await owner.post(client_at + "/update", headers=token)).status_code == 409

        # An older client cannot report its load; its NVIDIA cards are read with nvidia-smi.
        async with registry_db.tenant_transaction(OWNER) as conn:
            had = await conn.fetchval("SELECT inventory FROM public.devices WHERE id = $1", DEVICE)
        gpus = {"accelerators": {"gpus": [{"model": "NVIDIA GeForce RTX 3090"}]}}
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "UPDATE public.devices SET inventory = %s WHERE id = %s", (json.dumps(gpus), DEVICE)
            )

        async def old(owner_id: UUID, device_id: UUID, op: str, args: dict, **_: object):
            asked.append((op, args))
            if op == "system.info":
                return ResultPayload(ok=True, data={"allowed": ["/data"]})
            line = "0, NVIDIA GeForce RTX 3090, 61, 2048, 24576, 70\n"
            return ResultPayload(ok=True, data={"exit_code": 0, "stdout_tail": line})

        class OldLinks(Links):
            invoke = staticmethod(old)

            def online(self, owner_id: UUID, device_id: UUID) -> frozenset[str]:
                return frozenset({"shell"})

        asked.clear()
        app.state.device_links, app.state.device_loads = OldLinks(), None
        for _ in range(2):
            (now_card,) = (await owner.get(PULSE)).json()["items"]
        assert now_card["measured"] is False and now_card["load"]["cpu_pct"] is None
        assert now_card["load"]["gpus"][0]["mem_used_mb"] == 2048
        assert [op for op, _ in asked] == ["system.info", "shell.exec"]
        assert asked[1][1]["argv"][0] == "nvidia-smi" and asked[1][1]["cwd"] == "/data"
        assert now_card["load_at"] and now_card["load_error"] is None and not now_card["pending"]

        # A failure keeps the last reading and says why there is nothing newer.
        async def closed(owner_id: UUID, device_id: UUID, op: str, args: dict, **_: object):
            return ResultPayload(ok=True, data={"allowed": []})

        app.state.device_loads._folders.clear()
        app.state.device_links.invoke = closed
        clock.advance(timedelta(seconds=5))
        (now_card,) = (await owner.get(PULSE + "?fresh=true")).json()["items"]
        assert now_card["load_error"] == "no_folder" and now_card["load"]["gpus"]
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "UPDATE public.devices SET inventory = %s WHERE id = %s",
                (had if isinstance(had, str) else json.dumps(had), DEVICE),
            )
        del app.state.device_links
        # A steady heartbeat is no news; a late one is.
        clock.advance(timedelta(seconds=20))
        assert await store.change_link(link, "touch", clock.now())
        assert (await changed(owner, tag))[0] is False
        clock.advance(timedelta(seconds=100))
        came, body, tag = await changed(owner, tag)
        assert came and body["items"][0]["health"] == "unstable"

        # Sharing without `device.manage` shows the card, never the inventory or the route.
        now = clock.now()
        sharing = PostgresSharingStore(registry_db, PostgresEventLog(registry_db, clock))
        draft = Invitation(
            UUID(int=1562),
            DEVICE,
            OWNER.user_id,
            {"device.view": True},
            now,
            now + timedelta(days=1),
            None,
            1,
            False,
        )
        secret = sha256(b"synthetic-overview-invitation").digest()
        assert await sharing.invite(OWNER, draft, secret)
        grant = await sharing.redeem(OTHER, secret, UUID(int=1563), now)
        assert grant is not None
        _, body, seen = await changed(guest, "")
        (card,) = body["items"]
        assert card["device"]["shared_by"] == str(OWNER.user_id)
        assert card["inventory_summary"] is None and card["route"] is None and card["links"] == []
        changes = GrantChanges({"device.manage": True}, grace_seconds=0)
        assert await sharing.change(OWNER, grant.id, changes, now)
        came, body, seen = await changed(guest, seen)
        assert came and body["items"][0]["inventory_summary"] is not None
        assert await sharing.revoke(OWNER, grant.id, now)
        came, body, seen = await changed(guest, seen)
        assert came and body == {"items": []}

        summary = await owner.get(SUMMARY)
        assert summary.json() == {
            "devices_online": 1,
            "devices_total": 1,
            "model_accounts_invalid": 0,
            "channels_failing": 0,
            "usage_pct": None,
        }
        again = await owner.get(SUMMARY, headers={"If-None-Match": summary.headers["ETag"]})
        assert again.status_code == 304
        assert (await guest.get(SUMMARY)).json()["devices_total"] == 0

        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                """
                INSERT INTO public.devices (id, owner_kind, owner_id, name, labels, projects,
                    inventory, inventory_hash, excluded, public_key, cert_serial, cert_expires_at,
                    enrolled_at, last_inventory_at, protocol_version, client_version)
                SELECT gen_random_uuid(), owner_kind, owner_id, 'Desk ' || n, '{}', '{}',
                    '{"system":{"family":"linux"},"accelerators":{"gpus":[{"model":"A100"}]}}',
                    inventory_hash, '{}', public_key, '1' || lpad(to_hex(n), 6, '0'),
                    cert_expires_at, enrolled_at, last_inventory_at, 4, '0.1.0'
                FROM public.devices, generate_series(1, 99) AS n WHERE id = %s
                """,
                (DEVICE,),
            )
        took = []
        for _ in range(20):
            started = perf_counter()
            reply = await owner.get(OVERVIEW)
            took.append((perf_counter() - started) * 1000)
            assert len(reply.json()["items"]) == 100
        budgets = json.loads(Path("bench/budgets.json").read_text())
        assert sorted(took)[18] < budgets["device_overview_100_p95_ms"], took


@pytest.mark.integration
async def test_the_experiment_sdk_is_turned_on_and_off_per_device(
    migrated_database: DatabaseUrls, registry_db: Database, extra: None, tmp_path: Path
) -> None:
    origin = "https://mantle.example.test"
    clock = FakeClock(SystemClock().now())
    secrets = tmp_path / "secrets"
    await _seed(registry_db, secrets, clock)
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=2,
            secrets_dir=secrets,
            features=frozenset({"m1", "m2", "m5", "m6"}),
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    app.state.device_clock = clock
    transport = ASGITransport(app=app, client=("192.0.2.117", 12345))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(base_url=origin, transport=transport) as owner,
        AsyncClient(base_url=origin, transport=transport) as guest,
        AsyncClient(base_url=origin, transport=transport) as nobody,
        asyncio.timeout(40),
    ):
        while (db := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        auth = PostgresAuthStore(db)

        async def login(client: AsyncClient, ctx: TenantContext) -> dict[str, str]:
            user = await auth.user_by_id(ctx.user_id)
            assert user is not None
            digest = await app.state.password_hasher.hash_new(
                PASSWORD, username=user.username, email=user.email
            )
            await auth.update_user(user.id, {"password_hash": digest})
            reply = await client.post(
                "/v1/auth/login", json={"login": user.username, "password": PASSWORD}
            )
            assert reply.status_code == 200
            return {CSRF_HEADER: reply.json()["csrf_token"], "Origin": origin}

        mine, theirs = await login(owner, OWNER), await login(guest, OTHER)
        at = f"/v1/devices/{DEVICE}/sdk"
        # Being signed in is not enough to hand out access: the password is asked again.
        plain = await owner.post(at, headers=mine)
        assert plain.status_code == 401
        assert plain.json()["error"]["code"] == "step_up_required"
        for client, headers in ((owner, mine), (guest, theirs)):
            stepped = await client.post(
                "/v1/auth/step-up", json={"password": PASSWORD}, headers=headers
            )
            assert stepped.status_code == 204
            headers[CSRF_HEADER] = stepped.headers[CSRF_HEADER]

        # Offline: the page says so instead of a bare conflict.
        away = await owner.post(at, headers=mine)
        assert away.status_code == 409
        assert away.json()["error"]["details"] == {"reason": "offline"}

        class Links:
            features: frozenset[str] | None = None
            held: str | None = None
            answer = True
            problem: str | None = None

            def online(self, owner_id: UUID, device_id: UUID) -> frozenset[str] | None:
                return self.features if owner_id == OWNER.user_id else None

            async def invoke(
                self, owner_id: UUID, device_id: UUID, op: str, args: dict, **_: object
            ) -> ResultPayload:
                assert (owner_id, device_id, op) == (OWNER.user_id, DEVICE, "client.sdk")
                if not self.answer:
                    raise TimeoutError
                if "token" in args:
                    self.held = args["token"]
                data = {"own": False, "stored": bool(self.held), "problem": self.problem}
                return ResultPayload(ok=True, data=data)

        links = Links()
        app.state.device_links = links

        async def tokens() -> list[dict[str, Any]]:
            rows = (await owner.get("/v1/tokens")).json()["items"]
            return [r for r in rows if r["revoked_at"] is None]

        # Nobody else.
        for call in (nobody.get(at), nobody.post(at), nobody.delete(at)):
            assert (await call).status_code == 401
        for call in (
            guest.get(at),
            guest.post(at, headers=theirs),
            guest.delete(at, headers=theirs),
        ):
            assert (await call).status_code == 404
        assert (await owner.post(at)).status_code == 403
        assert (await owner.get("/v1/devices/not-an-id/sdk")).status_code == 422

        # Offline, or a client that does not know it.
        seen = await owner.get(at)
        assert seen.headers["Cache-Control"] == "no-store"
        assert (seen.json()["on"], seen.json()["device"]) == (False, "offline")
        assert (await owner.post(at, headers=mine)).status_code == 409
        links.features = frozenset({"client.update.v1"})
        assert (await owner.get(at)).json()["device"] == "old"
        assert (await owner.post(at, headers=mine)).status_code == 409
        assert await tokens() == []

        # A device that does not take the token leaves no token behind.
        links.features, links.answer = frozenset({"client.sdk.v1"}), False
        assert (await owner.get(at)).json()["device"] == "silent"
        assert (await owner.post(at, headers=mine)).status_code == 503
        assert await tokens() == []

        links.answer = True
        turned = await owner.post(at, headers=mine)
        assert turned.status_code == 200 and turned.json()["on"] is True
        assert links.held and links.held not in turned.text
        (token,) = await tokens()
        assert token["grants"] == [
            {
                "scope_pattern": f"user:{OWNER.user_id}/**",
                "ops": ["experiments.read", "experiments.write"],
                "confirm": "never",
            }
        ]
        first = {"Authorization": f"Bearer {links.held}"}
        assert (await nobody.get("/v1/experiment-projects", headers=first)).status_code == 200
        # Experiments are all it opens.
        assert (await nobody.get("/v1/devices", headers=first)).status_code == 403
        assert (await nobody.get(at, headers=first)).status_code in (401, 403)

        # Turning it on again replaces the token.
        assert (await owner.post(at, headers=mine)).status_code == 200
        assert len(await tokens()) == 1
        assert (await nobody.get("/v1/experiment-projects", headers=first)).status_code == 401
        links.problem = "unreachable"
        assert (await owner.get(at)).json()["problem"] == "unreachable"
        kept, links.held, links.problem = links.held, None, None
        assert (await owner.get(at)).json()["problem"] == "refused"
        links.held = kept

        # Everything only when the owner asks for it, and back again.
        assert (await owner.get(at)).json()["access"] == "experiments"
        assert (await owner.post(at, headers=mine, json={"access": "admin"})).status_code == 422
        wide = await owner.post(at, headers=mine, json={"access": "full"})
        assert wide.status_code == 200 and wide.json()["access"] == "full"
        (token,) = await tokens()
        assert set(token["grants"][0]["ops"]) == {op.value for op in GrantOperation}
        assert token["grants"][0]["scope_pattern"] == f"user:{OWNER.user_id}/**"
        whole = {"Authorization": f"Bearer {links.held}"}
        assert (await nobody.get("/v1/devices", headers=whole)).status_code == 200
        # It still cannot hand out access itself.
        assert (await nobody.post(at, headers=whole)).status_code in (401, 403)
        assert (await owner.post(at, headers=mine)).json()["access"] == "experiments"
        assert (await nobody.get("/v1/devices", headers=whole)).status_code == 401
        kept = links.held

        # Off works while the device is away.
        links.features = None
        second = {"Authorization": f"Bearer {kept}"}
        off = await owner.delete(at, headers=mine)
        assert (off.json()["on"], off.json()["device"]) == (False, "offline")
        assert (await nobody.get("/v1/experiment-projects", headers=second)).status_code == 401

        # Removing the device takes its access with it.
        links.features = frozenset({"client.sdk.v1"})
        assert (await owner.post(at, headers=mine)).status_code == 200
        app.state.device_links = None
        gone = await owner.post(f"/v1/devices/{DEVICE}/revoke", headers=mine)
        assert gone.status_code == 204 and await tokens() == []
        assert (await owner.get(at)).status_code == 404
