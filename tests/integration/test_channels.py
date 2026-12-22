"""Private destinations and the notification queue over real HTTP and PostgreSQL."""

import asyncio
import json
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import psycopg_url
from httpx2 import AsyncClient
from test_inbox import intent
from test_realtime_socket import PASSWORD, USERS, _gateway, _login_users
from test_realtime_socket import users as users
from test_task_store import ALICE, BOB
from test_task_store import task_db as task_db

from mantle.attention.delivery import Dispatcher
from mantle.attention.service import Attention
from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.substrate.channels import PostgresChannelStore
from mantle.substrate.channels_fakes import InMemoryChannelStore
from mantle.substrate.channels_protocol import (
    SEND,
    ChannelChange,
    ChannelChanged,
    ChannelLimit,
    ChannelMissing,
    NewChannel,
    Schedule,
    send_job,
    trial_job,
)
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.inbox import PostgresInboxStore
from mantle.substrate.jobs_protocol import Job
from mantle.worker import channel_worker

KEY = UUID(int=78200)
ADDRESS = "alerts@example.test"
BASE = "/v1/notification-channels"


@pytest.fixture
def clean_channels(migrated_database):
    yield
    ids = ([ALICE.user_id, BOB.user_id, *USERS],)
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        for sql in (
            "DELETE FROM public.notification_channels WHERE owner_id=ANY(%s::uuid[])",
            "DELETE FROM public.notifications WHERE owner_id=ANY(%s::uuid[])",
            "DELETE FROM public.notification_settings WHERE owner_id=ANY(%s::uuid[])",
            "DELETE FROM public.action_log WHERE owner_id=ANY(%s::uuid[])",
            "DELETE FROM admin.jobs WHERE owner_id=ANY(%s::uuid[]) AND kind IN ('notification.send','notification.morning')",
        ):
            conn.execute(sql, ids)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request):
    if request.param == "fake":
        return InMemoryChannelStore()
    db = request.getfixturevalue("task_db")
    request.getfixturevalue("clean_channels")
    return PostgresChannelStore(db, PostgresEventLog(db, SystemClock()))


def email():
    return NewChannel.model_validate(
        {"name": "Lab", "kind": "email", "destination": {"address": ADDRESS}}
    )


def leased(row, now):
    draft = send_job(ALICE.user_id, row, now)
    return Job(
        1,
        "interactive",
        SEND,
        ALICE.user_id,
        draft.payload,
        0,
        now,
        1,
        5,
        draft.idempotency_key,
        now + timedelta(seconds=30),
        None,
        now,
        None,
    )


async def test_ownership_proof_attempt_limit_and_revoke(store):
    now = SystemClock().now()
    row = await store.create(ALICE, KEY, email(), now)
    assert not row.enabled and ADDRESS not in row.model_dump_json()
    assert not await store.list_channels(BOB)
    job = leased(row, now)
    assert not await store.prepare(BOB, job, now)
    with pytest.raises(ChannelMissing):
        await store.finish(BOB, job, "sent", now)
    update = ChannelChange(version=1, minimum="high", enabled=True)
    for action in [
        lambda: store.verify(BOB, KEY, "12345678", now),
        lambda: store.resend(BOB, KEY, now),
        lambda: store.update(BOB, KEY, update),
        lambda: store.remove(BOB, KEY, 1),
        lambda: store.test(BOB, KEY, UUID(int=78300), now),
    ]:
        with pytest.raises(ChannelMissing):
            await action()
    with pytest.raises(ChannelChanged):
        await store.update(ALICE, KEY, update)
    with pytest.raises(ChannelLimit):
        await store.resend(ALICE, KEY, now)
    original = await store.prepare(ALICE, job, now)
    assert original.code and len(original.code) == 8 and ADDRESS not in repr(original)
    for _ in range(5):
        assert await store.verify(ALICE, KEY, "invalid!", now) is None
    with pytest.raises(ChannelChanged):
        await store.verify(ALICE, KEY, original.code, now)
    later = now + timedelta(minutes=1)
    row = await store.resend(ALICE, KEY, later)
    assert not await store.prepare(ALICE, job, now)
    job = leased(row, later)
    valid = await store.prepare(ALICE, job, later)
    await store.finish(ALICE, job, "sent", later)
    assert not await store.prepare(ALICE, job, later)
    attempts = await asyncio.gather(
        *(store.verify(ALICE, KEY, valid.code, later) for _ in range(2)), return_exceptions=True
    )
    assert sum(isinstance(r, ChannelChanged) for r in attempts) == 1
    current = (await store.list_channels(ALICE))[0]
    assert current.enabled and current.verified_at == later
    with pytest.raises(ChannelChanged):
        await store.update(ALICE, KEY, update)
    saved = await store.update(
        ALICE, KEY, ChannelChange(enabled=False, minimum="high", version=current.version)
    )
    assert not saved.enabled and saved.minimum == "high"
    with pytest.raises(ChannelChanged):
        await store.remove(ALICE, KEY, current.version)
    await store.remove(ALICE, KEY, saved.version)
    assert await store.list_channels(ALICE) == []


async def test_test_message_and_chosen_events(store):
    now = SystemClock().now()
    row = await store.create(ALICE, KEY, email(), now)
    with pytest.raises(ChannelChanged):
        await store.test(ALICE, KEY, UUID(int=78300), now)
    job = leased(row, now)
    message = await store.prepare(ALICE, job, now)
    await store.finish(ALICE, job, "sent", now)
    row = await store.verify(ALICE, KEY, message.code, now)
    assert row.kinds is None
    row = await store.update(
        ALICE,
        KEY,
        ChannelChange(
            enabled=False, minimum="high", version=row.version, kinds=("task.failed", "task.done")
        ),
    )
    assert row.kinds == ("task.failed", "task.done")
    later = now + timedelta(minutes=2)
    # A paused channel can still be tried, and the old result is gone.
    waiting = await store.test(ALICE, KEY, UUID(int=78301), later)
    assert waiting.last_result is None and waiting.version == row.version
    draft = trial_job(ALICE.user_id, waiting, later, UUID(int=78301))
    job = replace(leased(waiting, later), payload=draft.payload)
    outgoing = await store.prepare(ALICE, job, later)
    assert outgoing.test and outgoing.code is None and outgoing.notice is None
    await store.finish(ALICE, job, "sent", later)
    assert (await store.list_channels(ALICE))[0].last_result == "sent"


async def test_expiry_rate_limit_and_activity_owner(store):
    now = SystemClock().now()
    row = await store.create(ALICE, KEY, email(), now)
    message = await store.prepare(ALICE, leased(row, now), now)
    with pytest.raises(ChannelChanged):
        await store.verify(ALICE, KEY, message.code, now + timedelta(minutes=10))
    for n in range(7):
        await store.create(ALICE, UUID(int=78100 + n), email(), now)
    with pytest.raises(ChannelLimit):
        await store.create(ALICE, UUID(int=78109), email(), now)
    plan = Schedule(zone="Asia/Shanghai", hour=8, away_hours=6)
    assert not await store.activity(ALICE, now, KEY, settings=plan)
    assert await store.schedule(ALICE) == plan and not await store.schedule(BOB)
    with pytest.raises(ChannelMissing):
        await store.activity(BOB, now, KEY, job=leased(row, now))


@pytest.mark.integration
async def test_gateway_delivery_retries_activity_and_ciphertext(
    migrated_database, users, clean_channels, tmp_path
):
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, automation=True, documents=True) as server,
    ):
        url = server[0] + BASE
        state = server[1].state
        owner, other = await _login_users(migrated_database, server, http)
        mine = {"Cookie": owner.cookie, CSRF_HEADER: owner.csrf}
        theirs = {"Cookie": other.cookie, CSRF_HEADER: other.csrf}
        payload = {
            "kind": "telegram",
            "name": "Notebook",
            "destination": {"address": "993331234", "token": "1234567:" + "q" * 29},
        }
        assert (await http.get(url)).status_code == 401
        assert (
            await http.post(url, json=payload, headers={"Cookie": owner.cookie})
        ).status_code == 403
        assert (await http.post(url, json=payload, headers=mine)).status_code == 401
        for headers in (mine, theirs):
            step = await http.post(
                server[0] + "/v1/auth/step-up", headers=headers, json={"password": PASSWORD}
            )
            assert step.status_code == 204
            headers[CSRF_HEADER] = step.headers[CSRF_HEADER]
            headers["Cookie"] = "; ".join(
                s.split(";", 1)[0] for s in step.headers.get_list("set-cookie")
            )
        assert (await http.post(url, json={**payload, "name": ""}, headers=mine)).status_code == 422
        assert (
            await http.post(
                url,
                json={
                    "kind": "webhook",
                    "name": "Hook",
                    "destination": {"address": "https://example.test/send", "token": "x" * 30},
                },
                headers=mine,
            )
        ).status_code == 403
        created = await http.post(url, json=payload, headers=mine)
        assert created.status_code == 201, created.text
        channel = url + "/" + created.json()["id"]
        assert (await http.get(url, headers=theirs)).json()["items"] == []
        assert (
            await http.post(channel + "/verify", json={"code": "11111111"}, headers=theirs)
        ).status_code == 404
        foreign_delete = await http.delete(channel + "?version=1", headers=theirs)
        assert foreign_delete.status_code == 404
        clock = FakeClock(SystemClock().now())
        db = await state.databases.get()
        sent = []

        async def send(url, headers, body):
            sent.append((headers, json.loads(body)))
            return (503, b"") if len(sent) == 1 else (200, b'{"ok":true}')

        worker = channel_worker(
            db,
            clock,
            Settings(),
            dispatcher=Dispatcher(db.action_keys, "https://example.test", "", None, transport=send),
        )
        assert await worker.run_once() == 1
        assert (await http.get(url, headers=mine)).json()["items"][0]["last_result"] == "retrying"
        clock.advance(timedelta(seconds=15))
        assert await worker.run_once() == 1
        assert sent[0] == sent[1]
        code = sent[1][1]["text"].split()[-1]
        assert (
            await http.post(channel + "/verify", headers=mine, json={"code": code})
        ).status_code == 200
        assert (await http.post(channel + "/test", headers=theirs)).status_code == 404
        tried = await http.post(channel + "/test", headers=mine)
        assert tried.status_code == 202 and tried.json()["last_result"] is None
        assert await worker.run_once() == 1
        assert "测试通知" in sent.pop()[1]["text"]
        listing = await http.get(url, headers=mine)
        assert listing.json()["items"][0]["last_result"] == "sent"
        assert "no-store" in listing.headers["cache-control"]
        ctx = TenantContext(next(iter(USERS)))
        store = PostgresInboxStore(db, PostgresEventLog(db, clock))
        attention = Attention(store, clock, UUID7Source(clock), external=True)
        plan = {"zone": "Asia/Shanghai", "hour": 8, "away_hours": 6}
        assert (await http.put(url + "/schedule", headers=mine, json=plan)).status_code == 200
        assert (await http.post(url + "/activity", headers=mine)).status_code == 200
        notice = await attention.notify(ctx, intent(789))
        await attention.notify(ctx, intent(789))
        assert await worker.run_once() == 1
        assert len(sent) == 3 and "task.failed" in sent[-1][1]["text"]
        assert (await store.get(ctx, notice.id)).delivered.external == {
            created.json()["id"]: "sent"
        }
        low = await attention.notify(ctx, intent(791, "low"))
        promoted = await attention.notify(ctx, intent(791, "urgent"))
        assert low.id == promoted.id
        assert await worker.run_once() == 1 and len(sent) == 4
        await attention.notify(ctx, intent(790))
        version = (
            await http.patch(
                channel, headers=mine, json={"enabled": False, "minimum": "high", "version": 2}
            )
        ).json()["version"]
        assert await worker.run_once() == 1 and len(sent) == 4
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            crypt = conn.execute(
                "SELECT destination FROM public.notification_channels WHERE owner_id=%s",
                (ctx.user_id,),
            ).fetchone()[0]
            jobs = conn.execute(
                "SELECT payload FROM admin.jobs WHERE owner_id=%s", (ctx.user_id,)
            ).fetchall()
            assert (
                conn.execute(
                    "SELECT count(*) FROM public.action_log WHERE owner_id=%s AND action='notification.send'",
                    (ctx.user_id,),
                ).fetchone()[0]
                == 5
            )
        for secret in (payload["destination"]["token"], payload["destination"]["address"], code):
            assert (
                secret not in listing.text
                and secret.encode() not in crypt
                and secret not in str(jobs)
            )
        removed = await http.delete(channel + "?version=" + str(version), headers=mine)
        assert removed.status_code == 204


@pytest.mark.integration
async def test_visible_return_recovers_missed_digest_and_fences_old_job(task_db, clean_channels):

    from mantle.substrate.channels_protocol import MORNING, Summary
    from mantle.substrate.inbox_protocol import Intent, NoticeSource
    from mantle.substrate.jobs import PostgresJobQueue

    clock = FakeClock(SystemClock().now().replace(hour=21, minute=0, second=0, microsecond=0))
    events = PostgresEventLog(task_db, clock)
    repo = PostgresChannelStore(task_db, events)
    inbox = PostgresInboxStore(task_db, events)
    ids = UUID7Source(clock)
    attention = Attention(inbox, clock, ids, external=True)
    await repo.activity(
        ALICE, clock.now(), ids(), settings=Schedule(zone="UTC", hour=8, away_hours=6)
    )
    clock.advance(timedelta(hours=1))
    question = Intent(
        kind="task.waiting",
        priority="high",
        title="Choose",
        body="",
        source=NoticeSource(task_id=ids()),
    )
    await attention.notify(ALICE, question, night_policy="quiet")
    assert not await repo.activity(
        ALICE,
        clock.now(),
        ids(),
        settings=Schedule(zone="UTC", hour=10, away_hours=4),
        initialize=True,
    )
    assert (await repo.schedule(ALICE)).hour == 8
    from mantle.substrate.channel_queue import count_activity

    async with task_db.tenant_transaction(ALICE) as connection:
        await count_activity(
            connection, ALICE.user_id, completed=2, failed=1, requests=3, tokens=12
        )
    clock.advance(timedelta(hours=11))
    queue = PostgresJobQueue(task_db, kinds=(MORNING,))
    jobs = await queue.claim("background", 2, 30, clock.now())
    stale = next(j for j in jobs if j.owner_id == ALICE.user_id)
    responses = await asyncio.gather(*(repo.activity(ALICE, clock.now(), ids()) for _ in range(2)))
    assert [(v.questions, v.completed, v.failed, v.requests, v.tokens) for v in responses if v] == [
        (1, 2, 1, 3, 12)
    ]
    assert await repo.activity(ALICE, clock.now(), ids(), job=stale) is None
    assert await queue.complete(stale, clock.now())
    assert not (await inbox.page(BOB, "digest", clock.now()))[0]
    clock.advance(timedelta(hours=23))
    jobs = await queue.claim("background", 2, 30, clock.now())
    fresh = next(j for j in jobs if j.owner_id == ALICE.user_id)
    result = await repo.activity(ALICE, clock.now(), ids(), job=fresh)
    assert (
        result.questions == 1
        and result.completed == result.tokens == 0
        and await queue.complete(fresh, clock.now())
    )
    clock.advance(timedelta(minutes=2))
    assert not await repo.activity(ALICE, clock.now(), ids())
    entries, _ = await inbox.page(ALICE, "digest", clock.now())
    assert [
        Summary.model_validate_json(n.body).questions for n in entries if n.kind == "digest.ready"
    ] == [1, 1]
