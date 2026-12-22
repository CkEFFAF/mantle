"""Exercise scoped invitations, guest permissions and audited grant changes."""

import asyncio
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from uuid import UUID

import pytest
from conftest import DatabaseUrls
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_device_links import _seed
from test_device_store import DEVICE, OTHER, OWNER, Stores
from test_device_store import registry_db as registry_db
from test_device_store import stores as stores

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.errors import MantleError
from mantle.core.fakes import FakeClock
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.fabric.sharing import permissions
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database
from mantle.substrate.devices_fakes import InMemoryDeviceRegistry
from mantle.substrate.devices_protocol import CapabilityAd
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.shares import PostgresSharingStore
from mantle.substrate.shares_fakes import InMemorySharingStore
from mantle.substrate.shares_protocol import GrantChanges, Invitation, InvitationLimit, SharingStore

STRANGER = TenantContext(UUID(int=1500))


def _sharing(stores: Stores) -> SharingStore:
    if stores.database is not None:
        assert isinstance(stores.events, PostgresEventLog)
        return PostgresSharingStore(stores.database, stores.events)
    assert isinstance(stores.devices, InMemoryDeviceRegistry)
    assert isinstance(stores.events, InMemoryEventLog)
    fake = InMemorySharingStore(stores.devices, stores.events)
    fake.usernames = {OWNER.user_id: "b03_owner", OTHER.user_id: "b03_other"}
    return fake


async def test_invitation_is_single_use_and_grants_are_visible_only_to_parties(
    stores: Stores,
) -> None:
    _, enroll = await stores.issue(1510)
    now = stores.clock.now()
    assert await stores.devices.enroll(enroll, now, stores.candidate) is not None
    assert await stores.devices.replace_ads(
        OWNER, DEVICE, [CapabilityAd("files.read", 1, {}, {"mode": "ask"}, "ok", now)]
    )
    sharing = _sharing(stores)
    draft = Invitation(
        UUID(int=1511),
        DEVICE,
        OWNER.user_id,
        {"device.view": True},
        now,
        now + timedelta(days=1),
        None,
        1,
        True,
    )
    token = sha256(b"synthetic-invitation-fixture").digest()
    assert not await sharing.invite(OTHER, draft, token)
    assert await sharing.invite(OWNER, draft, token)
    results = await asyncio.gather(
        *(sharing.redeem(OTHER, token, UUID(int=1512 + index), now) for index in range(4))
    )
    (grant,) = [result for result in results if result is not None]
    assert grant.status(now) == "pending_confirmation"
    assert await sharing.shared_devices(OTHER, now) == []
    assert await sharing.grants(STRANGER, DEVICE) == []
    assert await sharing.grants(OTHER, DEVICE) == [grant]
    assert await sharing.grants(OWNER, DEVICE) == [grant]
    # Only the owner learns who the device is shared with.
    assert await sharing.grantee_names(OWNER, DEVICE) == {OTHER.user_id: "b03_other"}
    assert await sharing.grantee_names(OTHER, DEVICE) == {}
    assert await sharing.confirm(OTHER, draft.id, None, True, now) is None
    assert await sharing.confirm(OWNER, draft.id, None, True, now) is not None
    (visible,) = await sharing.shared_devices(OTHER, now)
    assert visible.owner_id == OWNER.user_id and visible.inventory is None
    assert [ad.capability for ad in await sharing.shared_capabilities(OTHER, DEVICE, now)] == [
        "files.read"
    ]
    assert await sharing.shared_capabilities(STRANGER, DEVICE, now) == []
    assert not await sharing.edit_shared(OTHER, DEVICE, now, name="Denied", labels=None)
    amended = GrantChanges({"device.manage": True}, grace_seconds=7)
    assert await sharing.change(OTHER, grant.id, amended, now) is None
    assert await sharing.change(OWNER, grant.id, amended, now) is not None
    assert await sharing.edit_shared(OTHER, DEVICE, now, name="Guest label", labels=())
    (visible,) = await sharing.shared_devices(OTHER, now)
    assert visible.inventory is not None and visible.name == "Guest label"
    if stores.database is not None:
        async with stores.database.tenant_transaction(OTHER) as db:
            assert (
                await db.fetchval("SELECT count(*) FROM public.devices WHERE id = $1", DEVICE) == 0
            )
            assert (
                await db.fetchval(
                    "SELECT count(*) FROM public.capability_ads WHERE device_id = $1", DEVICE
                )
                == 0
            )
    assert await sharing.revoke(OTHER, grant.id, now) is None
    revoked = await sharing.revoke(OWNER, grant.id, now)
    assert revoked is not None and revoked.status(now) == "revoking"
    assert revoked.status(now + timedelta(seconds=7)) == "revoked"
    assert await sharing.shared_devices(OTHER, now) == []
    for actor in (OWNER, OTHER):
        kinds = {event.type for event in await stores.events.list(actor)}
        assert {
            "invitation.redeemed",
            "invitation.confirmed",
            "grant.created",
            "grant.changed",
            "grant.revoked",
            "device.updated",
        } <= kinds


async def test_wrong_claim_limit_is_per_account_and_resets_at_the_hour(stores: Stores) -> None:
    _, enroll = await stores.issue(1520)
    now = stores.clock.now()
    assert await stores.devices.enroll(enroll, now, stores.candidate)
    sharing = _sharing(stores)
    for index in range(10):
        assert await sharing.redeem(OTHER, b"", UUID(int=1521 + index), now) is None
    with pytest.raises(InvitationLimit):
        await sharing.redeem(OTHER, b"", UUID(int=1540), now)
    assert await sharing.redeem(OWNER, b"", UUID(int=1541), now) is None
    assert await sharing.redeem(OTHER, b"", UUID(int=1542), now + timedelta(hours=1)) is None


@pytest.mark.integration
@pytest.mark.parametrize("stores", ("postgres",), indirect=True)
async def test_invitation_claim_requires_the_authenticated_grantee(stores: Stores) -> None:
    db = stores.database
    assert db is not None
    _, enroll = await stores.issue(1545)
    now = stores.clock.now()
    assert await stores.devices.enroll(enroll, now, stores.candidate)
    draft = Invitation(
        UUID(int=1546),
        DEVICE,
        OWNER.user_id,
        {"device.view": True},
        now,
        now + timedelta(hours=1),
        None,
        1,
        True,
    )
    token = sha256(b"scoped-invitation-fixture").digest()
    sharing = _sharing(stores)
    assert await sharing.invite(OWNER, draft, token)

    statement = "SELECT outcome FROM public.mantle_redeem_invitation($1, $2, $3, $4)"
    grant_id = UUID(int=1547)
    async with db.unscoped_transaction() as connection:
        assert (
            await connection.fetchval(statement, token, grant_id, OTHER.user_id, now) == "not_found"
        )
    async with db.tenant_transaction(OWNER) as connection:
        assert (
            await connection.fetchval(statement, token, grant_id, OTHER.user_id, now) == "not_found"
        )
        assert (
            await connection.fetchval(
                "SELECT uses FROM public.device_invitations WHERE id = $1", draft.id
            )
            == 0
        )
        assert (
            await connection.fetchval(
                "SELECT count(*) FROM auth.rate_buckets WHERE key = $1",
                f"device:invite:{OTHER.user_id}",
            )
            == 0
        )
    assert await sharing.grants(OTHER, DEVICE) == []

    grant = await sharing.redeem(OTHER, token, grant_id, now)
    assert grant is not None and grant.grantee_id == OTHER.user_id


@pytest.mark.integration
async def test_device_sharing_http_journey(
    migrated_database: DatabaseUrls, registry_db: Database, tmp_path: Path
) -> None:
    origin = "https://mantle.example.test"
    clock = FakeClock(SystemClock().now())
    secrets = tmp_path / "secrets"
    await _seed(registry_db, secrets, clock)
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=1,
            secrets_dir=secrets,
            features=frozenset({"m1"}),
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    app.state.device_clock = clock
    transport = ASGITransport(app=app, client=("192.0.2.115", 12345))
    password = "synthetic cherry sky and sandy fields"
    async with (
        app.router.lifespan_context(app),
        AsyncClient(base_url=origin, transport=transport) as owner,
        AsyncClient(base_url=origin, transport=transport) as guest,
        asyncio.timeout(20),
    ):
        while (db := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        auth = PostgresAuthStore(db)

        async def login(client: AsyncClient, ctx: TenantContext) -> dict[str, str]:
            user = await auth.user_by_id(ctx.user_id)
            assert user is not None
            digest = await app.state.password_hasher.hash_new(
                password, username=user.username, email=user.email
            )
            await auth.update_user(user.id, {"password_hash": digest})
            logged_in = await client.post(
                "/v1/auth/login", json={"login": user.username, "password": password}
            )
            assert logged_in.status_code == 200
            return {CSRF_HEADER: logged_in.json()["csrf_token"]}

        owner_headers = await login(owner, OWNER)
        guest_headers = await login(guest, OTHER)
        root = f"/v1/devices/{DEVICE}"
        create = root + "/invitations"
        body = {"permissions": "use"}
        assert (await owner.post(create, json=body, headers=owner_headers)).status_code == 401
        stepped = await owner.post(
            "/v1/auth/step-up", json={"password": password}, headers=owner_headers
        )
        assert stepped.status_code == 204
        owner_headers = {CSRF_HEADER: stepped.headers[CSRF_HEADER]}
        issue_headers = {**owner_headers, "Idempotency-Key": str(UUID(int=1550))}
        issued = await owner.post(create, json=body, headers=issue_headers)
        assert issued.status_code == 201
        code = issued.json()["code"]
        again = await owner.post(create, json=body, headers=issue_headers)
        assert (
            again.status_code == 201
            and again.json()["code"] is None
            and again.json()["link"] is None
        )
        assert (await guest.get(root)).status_code == 404
        claim = await guest.post(
            "/v1/invitations/redeem", json={"code": code}, headers=guest_headers
        )
        assert claim.status_code == 202 and claim.json()["status"] == "pending_confirmation"
        grant_path = "/v1/grants/" + claim.json()["id"]
        confirm = f"/v1/invitations/{issued.json()['id']}/confirm"
        assert (await guest.get(root)).status_code == 404
        assert (
            await guest.post(confirm, json={"approve": True}, headers=guest_headers)
        ).status_code == 404
        assert (
            await owner.post(confirm, json={"approve": True}, headers=owner_headers)
        ).status_code == 204
        assert (await guest.get(root)).json()["shared_by"] == str(OWNER.user_id)
        assert (await guest.get(root + "/inventory")).status_code == 404
        assert (await guest.get(root + "/capabilities")).status_code == 200
        assert (await guest.get(root + "/events")).status_code == 404
        assert (await guest.get("/v1/devices")).json()["items"][0]["id"] == str(DEVICE)
        assert (await guest.post(grant_path + "/revoke", headers=guest_headers)).status_code == 404
        revised = await owner.patch(
            grant_path,
            json={"permissions": {"device.manage": True}, "grace_seconds": 5},
            headers=owner_headers,
        )
        assert revised.status_code == 200
        assert (await guest.get(root + "/inventory")).status_code == 200
        assert (
            await guest.patch(root, json={"name": "Shared studio"}, headers=guest_headers)
        ).status_code == 200
        assert (await owner.get(root)).json()["name"] == "Shared studio"
        assert (await owner.post(grant_path + "/revoke", headers=owner_headers)).status_code == 204
        assert (await guest.get(root)).status_code == 404
        assert (await guest.get(root + "/grants")).json()[0]["status"] == "revoking"
        clock.advance(timedelta(seconds=5))
        assert (await guest.get(root + "/grants")).json()[0]["status"] == "revoked"


def test_custom_permissions_only_accept_named_capabilities_and_absolute_folders() -> None:
    assert permissions({"files.read": ["/shared/docs", "D:\\Guest"], "device.manage": False}) == {
        "files.read": ["/shared/docs", "D:\\Guest"]
    }
    for invalid in (
        {"files.read": ["../../fixtures"]},
        {"device.manage": []},
        {"capability.use:": True},
        {"device.view": False},
    ):
        with pytest.raises(MantleError):
            permissions(invalid)


async def test_guest_jobs_are_grant_bound_and_audited_for_both_users(stores: Stores):
    _, enroll = await stores.issue(1580)
    now = stores.clock.now()
    assert await stores.devices.enroll(enroll, now, stores.candidate)
    sharing = _sharing(stores)
    draft = Invitation(
        UUID(int=1581),
        DEVICE,
        OWNER.user_id,
        {"device.view": True},
        now,
        now + timedelta(hours=1),
        None,
        1,
        True,
    )
    token = sha256(b"shared-job-fixture").digest()
    assert await sharing.invite(OWNER, draft, token)
    grant = await sharing.redeem(OTHER, token, UUID(int=1582), now)
    assert grant
    job = UUID(int=1583)
    assert not await sharing.guest_job(OTHER, DEVICE, grant.id, job, "started", now)
    assert await sharing.confirm(OWNER, draft.id, None, True, now)
    assert not await sharing.guest_job(OTHER, DEVICE, grant.id, job, "started", now)
    assert await sharing.change(
        OWNER, grant.id, GrantChanges({"exec": True, "device.view": True}, grace_seconds=2), now
    )
    for wrong in (OWNER, STRANGER):
        assert not await sharing.guest_job(wrong, DEVICE, grant.id, job, "started", now)
    assert not await sharing.guest_job(OTHER, UUID(int=1584), grant.id, job, "started", now)
    assert await sharing.guest_job(OTHER, DEVICE, grant.id, job, "started", now)
    assert await sharing.guest_job(OTHER, DEVICE, grant.id, job, "finished", now)
    second = UUID(int=1585)
    assert await sharing.guest_job(OTHER, DEVICE, grant.id, second, "started", now)
    assert await sharing.revoke(OWNER, grant.id, now)
    assert not await sharing.guest_job(OTHER, DEVICE, grant.id, second, "finished", now)
    assert not await sharing.guest_job(OTHER, DEVICE, grant.id, second, "started", now)
    assert await sharing.guest_job(OTHER, DEVICE, grant.id, second, "cancelled", now)
    for actor in (OWNER, OTHER):
        activity = await sharing.guest_history(actor, DEVICE)
        assert [a.stage for a in activity] == ["cancelled", "started", "finished", "started"]
        assert all(a.grantee_id == OTHER.user_id for a in activity)
        assert not await sharing.guest_history(actor, UUID(int=1584))
        history = [e.payload for e in await stores.events.list(actor) if e.type == "guest.job"]
        assert len(history) == 4
        assert {row["stage"] for row in history} == {"started", "finished", "cancelled"}
        assert all(
            set(row) == {"user_id", "device_id", "grantee_id", "grant_id", "job_id", "stage"}
            for row in history
        )
    assert not await sharing.guest_history(STRANGER, DEVICE)
    assert not [e for e in await stores.events.list(STRANGER) if e.type == "guest.job"]


@pytest.mark.integration
async def test_guest_job_http_requires_consent_live_grant_and_current_session(
    migrated_database: DatabaseUrls, registry_db: Database, tmp_path: Path
) -> None:
    origin = "https://mantle.example.test"
    clock = FakeClock(SystemClock().now())
    secrets = tmp_path / "secrets"
    await _seed(registry_db, secrets, clock)
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=3,
            secrets_dir=secrets,
            features=frozenset({"m1", "m2", "m6"}),
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    app.state.device_clock = clock
    transport = ASGITransport(app=app, client=("192.0.2.115", 12345))
    password = "synthetic cherry sky and sandy fields"
    async with (
        app.router.lifespan_context(app),
        AsyncClient(base_url=origin, transport=transport) as owner,
        AsyncClient(base_url=origin, transport=transport) as guest,
        asyncio.timeout(20),
    ):
        while (db := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        auth = PostgresAuthStore(db)

        async def login(client: AsyncClient, ctx: TenantContext) -> dict[str, str]:
            user = await auth.user_by_id(ctx.user_id)
            assert user is not None
            digest = await app.state.password_hasher.hash_new(
                password, username=user.username, email=user.email
            )
            await auth.update_user(user.id, {"password_hash": digest})
            logged_in = await client.post(
                "/v1/auth/login", json={"login": user.username, "password": password}
            )
            assert logged_in.status_code == 200
            return {CSRF_HEADER: logged_in.json()["csrf_token"]}

        owner_headers = await login(owner, OWNER)
        guest_headers = await login(guest, OTHER)
        root = f"/v1/devices/{DEVICE}"
        from mantle_protocol import ResultPayload

        from mantle.substrate.events import PostgresEventLog
        from mantle.substrate.shares import PostgresSharingStore

        shares = PostgresSharingStore(db, PostgresEventLog(db, clock))
        now = clock.now()
        draft = Invitation(
            UUID(int=1631),
            DEVICE,
            OWNER.user_id,
            {"exec": True, "device.view": True},
            now,
            now + timedelta(hours=1),
            None,
            1,
            True,
        )
        token = sha256(b"guest-job-api-fixture").digest()
        assert await shares.invite(OWNER, draft, token)
        grant = await shares.redeem(OTHER, token, UUID(int=1632), now)
        assert grant is not None
        url = root + "/guest-jobs"
        data = {"input": "private document", "timeout_s": 6, "confirmed": True}
        assert (await guest.post(url, json=data, headers=guest_headers)).status_code == 404
        assert await shares.confirm(OWNER, draft.id, None, True, now)
        assert (await owner.post(url, json=data, headers=owner_headers)).status_code == 404
        assert (await guest.post(url, json=data)).status_code == 403
        assert (
            await guest.post(url, json={**data, "confirmed": False}, headers=guest_headers)
        ).status_code == 403
        for change in (
            {"image": "other"},
            {"input": "国" * 5500},
            {"timeout_s": 301},
            {"argv": ["test"]},
        ):
            assert (
                await guest.post(url, json={**data, **change}, headers=guest_headers)
            ).status_code == 422
        assert (await guest.post(url, json=data, headers=guest_headers)).status_code == 503
        started = asyncio.Event()
        finish = asyncio.Event()

        class Links:
            count = 0

            def online(self, owner, device):
                assert owner == OWNER.user_id and device == DEVICE
                return frozenset({"invoke.v1", "guest.v1"})

            async def invoke(self, owner, device, op, args, *, run_id, timeout_s):
                assert owner == OWNER.user_id and device == DEVICE and args["job_id"] == str(run_id)
                if op == "guest.finish":
                    assert set(args) == {"job_id"}
                    finish.set()
                    return ResultPayload(ok=True, data={"signalled": True})
                assert op == "guest.job" and args == {
                    "input": data["input"],
                    "timeout_s": 6,
                    "job_id": str(run_id),
                }
                self.count += 1
                if self.count > 1:
                    started.set()
                    await finish.wait()
                return ResultPayload(ok=True, data={"exit_code": 0, "output": "private result"})

        real = getattr(app.state, "device_links", None)
        links = Links()
        app.state.device_links = links
        try:
            await auth.update_user(OWNER.user_id, {"status": "suspended"})
            assert (await guest.post(url, json=data, headers=guest_headers)).status_code == 404
            assert not await shares.guest_job(
                OTHER, DEVICE, grant.id, UUID(int=1635), "finished", now
            )
            assert links.count == 0
            await auth.update_user(OWNER.user_id, {"status": "active"})
            reply = await guest.post(url, json=data, headers=guest_headers)
            assert reply.status_code == 200 and reply.json() == {
                "exit_code": 0,
                "output": "private result",
            }
            request = asyncio.create_task(guest.post(url, json=data, headers=guest_headers))
            await asyncio.wait_for(started.wait(), 3)
            assert await shares.revoke(OWNER, grant.id, clock.now())
            assert (await guest.post(url, json=data, headers=guest_headers)).status_code == 404
            denied = await asyncio.wait_for(request, 3)
            assert denied.status_code == 404 and "private" not in denied.text
            assert finish.is_set() and links.count == 2
            for client in (owner, guest):
                history = await client.get(url)
                assert history.status_code == 200 and "private" not in history.text
                assert [row["stage"] for row in history.json()] == [
                    "cancelled",
                    "started",
                    "finished",
                    "started",
                ]
        finally:
            app.state.device_links = real
