"""Calendar subscription and ICS import over HTTP (D-06)."""

import asyncio
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.fakes import FakeClock
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.gateway.app import create_app
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.database import Database

PASSWORD = "synthetic cherry sky and sandy fields"


@pytest.mark.integration
async def test_daily_calendar_feed_http(
    migrated_database: DatabaseUrls, group_db: Database, tmp_path: Path
) -> None:
    origin = "https://mantle.example.test"
    secrets = tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, FakeClock(SystemClock().now()))
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=2,
            secrets_dir=secrets,
            features=frozenset({"m1", "m2"}),
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    transport = ASGITransport(app=app, client=("192.0.2.126", 12345))
    try:
        async with (
            app.router.lifespan_context(app),
            AsyncClient(base_url=origin, transport=transport) as owner,
            AsyncClient(base_url=origin, transport=transport) as stranger,
            asyncio.timeout(30),
        ):
            while (db := await app.state.databases.get()) is None:
                await asyncio.sleep(0.01)
            auth = PostgresAuthStore(db)

            async def login(
                client: AsyncClient, user_id: UUID, *, step_up: bool = True
            ) -> dict[str, str]:
                user = await auth.user_by_id(user_id)
                assert user is not None
                digest = await app.state.password_hasher.hash_new(
                    PASSWORD, username=user.username, email=user.email
                )
                await auth.update_user(user.id, {"password_hash": digest})
                reply = await client.post(
                    "/v1/auth/login", json={"login": user.username, "password": PASSWORD}
                )
                assert reply.status_code == 200
                if not step_up:
                    return {CSRF_HEADER: reply.json()["csrf_token"]}
                stepped = await client.post(
                    "/v1/auth/step-up",
                    json={"password": PASSWORD},
                    headers={CSRF_HEADER: reply.json()["csrf_token"]},
                )
                assert stepped.status_code == 204
                return {CSRF_HEADER: stepped.headers[CSRF_HEADER]}

            assert (await owner.get("/v1/daily/calendar-feed")).status_code == 401
            plain = await login(owner, OWNER, step_up=False)
            theirs = await login(stranger, STRANGER, step_up=True)
            assert (await owner.get("/v1/daily/calendar-feed")).json() == {
                "active": False,
                "created_at": None,
                "last_used_at": None,
                "url": None,
            }
            ics = "\r\n".join(
                [
                    "BEGIN:VCALENDAR",
                    "BEGIN:VEVENT",
                    "UID:feed-test-1",
                    "SUMMARY:组会",
                    "DTSTART:20261221T060000Z",
                    "DTEND:20261221T070000Z",
                    "END:VEVENT",
                    "END:VCALENDAR",
                ]
            )
            assert (
                await owner.post("/v1/daily/calendar/import", json={"ics": "nope"}, headers=plain)
            ).status_code == 422
            first = await owner.post("/v1/daily/calendar/import", json={"ics": ics}, headers=plain)
            assert first.status_code == 201 and first.json()["imported"] == 1
            again = await owner.post("/v1/daily/calendar/import", json={"ics": ics}, headers=plain)
            assert again.json() == {"imported": 0, "skipped": 1, "recurring": 0}
            # Creating the link needs a recent password check.
            assert (await owner.post("/v1/daily/calendar-feed", headers=plain)).status_code == 401
            stepped = await login(owner, OWNER, step_up=True)
            made = await owner.post("/v1/daily/calendar-feed", headers=stepped)
            assert made.status_code == 200 and made.headers["cache-control"] == "no-store"
            url = made.json()["url"]
            path = url[url.index("/v1/") :]
            assert path.startswith("/v1/daily/feeds/") and path.endswith(".ics")
            status = (await owner.get("/v1/daily/calendar-feed")).json()
            assert status["active"] and status["url"] is None  # the secret is shown once
            # The feed needs no session: an anonymous client with the URL can read it.
            async with AsyncClient(base_url=origin, transport=transport) as calendar_app:
                feed = await calendar_app.get(path)
                assert feed.status_code == 200, feed.text
                assert feed.headers["content-type"].startswith("text/calendar")
                assert "SUMMARY:组会" in feed.text and "BEGIN:VCALENDAR" in feed.text
                wrong = path[: -len(".ics") - 4] + "xxxx.ics"
                assert (await calendar_app.get(wrong)).status_code == 404
                # Another account's events never appear, and it cannot revoke the owner's link.
                await stranger.delete("/v1/daily/calendar-feed", headers=theirs)
                assert (await calendar_app.get(path)).status_code == 200
                rotated = await owner.post("/v1/daily/calendar-feed", headers=stepped)
                assert (await calendar_app.get(path)).status_code == 404  # old link stops
                new_path = rotated.json()["url"][rotated.json()["url"].index("/v1/") :]
                assert (await calendar_app.get(new_path)).status_code == 200
                assert (
                    await owner.delete("/v1/daily/calendar-feed", headers=stepped)
                ).status_code == 204
                assert (await calendar_app.get(new_path)).status_code == 404
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            owners = ([OWNER, STRANGER],)
            for sql in (
                "DELETE FROM public.daily_calendar_feeds WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.daily_events WHERE owner_id = ANY(%s::uuid[])",
                "DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])",
            ):
                conn.execute(sql, owners)
