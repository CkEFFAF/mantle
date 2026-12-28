"""Inbox contract, real queue leases, WS backfill and session/PAT boundaries."""

import asyncio
import json
from datetime import timedelta
from pathlib import Path
from time import perf_counter
from typing import get_args, get_type_hints
from uuid import UUID

import psycopg
import pytest
from conftest import psycopg_url
from httpx2 import AsyncClient
from inbox_actions import read_action
from test_device_access_store import ALICE as DEVICE_OWNER
from test_device_access_store import BOT, LAPTOP
from test_device_access_store import access_db as access_db
from test_realtime_socket import PASSWORD, USERS, _gateway, _login_users, _next
from test_realtime_socket import users as users
from test_task_store import ALICE, BOB, World
from test_task_store import task_db as task_db
from websockets.asyncio.client import connect

from mantle.attention.service import Attention
from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.tenancy import TenantContext
from mantle.runtime.tasks import TaskService
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import ConversationDraft, MessageDraft
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.device_access_protocol import ApprovalDraft
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.inbox import _LIVE, PostgresInboxStore
from mantle.substrate.inbox_delivery import schedule_notice
from mantle.substrate.inbox_fakes import InMemoryInboxStore
from mantle.substrate.inbox_protocol import (
    DELIVER,
    NOTICE_TEXT,
    Channels,
    Intent,
    MissingNotice,
    NoticeSource,
    NoticeTask,
    Preferences,
    StaleSettings,
)
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import TaskDraft, Transition
from mantle.worker import inbox_worker


def test_all_scheduled_notice_sources_have_a_delivery_check():
    assert set(get_args(get_type_hints(schedule_notice)["source"])) == set(_LIVE)


def intent(n=1, priority="normal"):
    return Intent(
        kind="task.failed",
        priority=priority,
        title="Task failed",
        body="",
        source=NoticeSource(task_id=UUID(int=n)),
    )


@pytest.fixture
def cleanup(migrated_database):
    yield
    ids = [ALICE.user_id, BOB.user_id, DEVICE_OWNER.user_id, *USERS]
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute("DELETE FROM public.notifications WHERE owner_id=ANY(%s::uuid[])", (ids,))
        conn.execute(
            "DELETE FROM public.notification_settings WHERE owner_id=ANY(%s::uuid[])", (ids,)
        )
        conn.execute(
            "DELETE FROM admin.jobs WHERE owner_id=ANY(%s::uuid[]) AND kind='notification.deliver'",
            (ids,),
        )


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def inbox(request):
    clock = FakeClock(SystemClock().now())
    if request.param == "postgres":
        db = request.getfixturevalue("task_db")
        request.getfixturevalue("cleanup")
        store = PostgresInboxStore(db, PostgresEventLog(db, clock))
    else:
        store = InMemoryInboxStore(InMemoryEventLog(clock))
    return Attention(store, clock, UUID7Source(clock)), clock


async def test_inbox_unread_and_snooze_filters_are_owner_scoped(inbox):
    service, clock = inbox
    store = service.store
    now = clock.now()
    initial = Preferences(version=0)
    saved = await store.save(ALICE, Preferences(version=0, channels=Channels(minimum="high")))
    assert saved.version == 1 and await store.preferences(ALICE) == saved
    assert await store.preferences(BOB) == initial
    with pytest.raises(StaleSettings):
        await store.save(ALICE, initial)
    digest = await service.notify(ALICE, intent())
    assert (await store.page(ALICE, "digest", now)) == ([digest], 0)
    await store.change(ALICE, [digest.id], "snooze", now, now + timedelta(minutes=1))
    assert await store.page(ALICE, "digest", now) == ([], 0)
    await store.change(ALICE, [digest.id], "resume", now)
    assert (await store.page(ALICE, "inbox", now)) == ([], 0)
    row = await service.notify(ALICE, intent(2, "high"))
    other = await service.notify(BOB, intent(2, "high"))
    assert await store.get(ALICE, row.id) == row
    assert await store.page(BOB, "inbox", now) == ([other], 1)
    with pytest.raises(MissingNotice):
        await store.get(BOB, row.id)
    with pytest.raises(MissingNotice):
        await store.change(BOB, [other.id, row.id], "read", now)
    assert (await store.get(BOB, other.id)).read_at is None
    await store.change(ALICE, [row.id], "read", now)
    await store.change(ALICE, [row.id], "snooze", now, now + timedelta(hours=1))
    assert (await store.page(ALICE, "inbox", now)) == ([], 0)
    assert (await store.page(ALICE, "later", now))[0][0].id == row.id
    assert (await store.page(ALICE, "unread", now + timedelta(hours=1)))[1] == 1
    await store.change(ALICE, [row.id], "resume", now)
    await store.change(ALICE, [row.id], "read", now)
    assert (await store.page(ALICE, "unread", now)) == ([], 0)
    await store.change(ALICE, [row.id], "unread", now)
    assert (await store.page(ALICE, "inbox", now))[1] == 1
    await store.resolve(ALICE, other.key, now)
    assert (await store.get(BOB, other.id)).read_at is None
    await store.resolve(BOB, other.key, now)
    assert (await store.get(BOB, other.id)).read_at == now
    await store.change(BOB, [other.id], "snooze", now, now + timedelta(hours=1))
    await store.resolve(BOB, other.key, now)
    assert (await store.page(BOB, "later", now))[0][0].id == other.id


async def test_window_rotation_and_stable_pagination_preserve_unread_history(inbox):
    service, clock = inbox
    store = service.store
    first = await service.notify(ALICE, intent())
    clock.advance(timedelta(minutes=9, seconds=59))
    merged = await service.notify(ALICE, intent())
    assert merged.id == first.id and merged.count == 2
    clock.advance(timedelta(seconds=1))
    latest = await service.notify(ALICE, intent())
    assert latest.id != first.id and latest.count == 1
    await store.change(ALICE, [latest.id], "read", clock.now())
    fresh = await service.notify(ALICE, intent())
    await store.change(ALICE, [latest.id], "unread", clock.now())
    (head,), count = await store.page(ALICE, "inbox", clock.now(), limit=1)
    assert head == fresh and count == 3
    rows, count = await store.page(ALICE, "inbox", clock.now(), before=(head.updated_at, head.id))
    assert [n.id for n in rows] == [latest.id, first.id] and count == 3
    await store.resolve(ALICE, first.key, clock.now())
    assert (await store.page(ALICE, "unread", clock.now())) == ([], 0)


@pytest.mark.integration
async def test_parallel_delivery_and_settings_version(task_db, cleanup):
    clock = FakeClock(SystemClock().now())
    store = PostgresInboxStore(task_db, PostgresEventLog(task_db, clock))
    service = Attention(store, clock, UUID7Source(clock))
    outcomes = await asyncio.gather(
        *(store.save(ALICE, Preferences(version=0)) for _ in range(2)), return_exceptions=True
    )
    assert sum(isinstance(r, StaleSettings) for r in outcomes) == 1
    rows = await asyncio.gather(*(service.notify(ALICE, intent()) for _ in range(8)))
    assert len({row.id for row in rows}) == 1
    (merged,), count = await store.page(ALICE, "inbox", clock.now())
    assert count == 1 and merged.count == 8


@pytest.mark.integration
async def test_task_transaction_worker_retry_and_terminal_state(task_db, cleanup, monkeypatch):
    clock = FakeClock(SystemClock().now())
    task_db.inbox_enabled = True
    events = PostgresEventLog(task_db, clock)
    world = World(
        PostgresTaskStore(task_db, events), PostgresBotStore(task_db, events), events, clock
    )
    bot = await world.bot(ALICE, "alerts")
    task = await world.task(ALICE, bot, "Private task")
    await TaskService(world.tasks, clock, world.id).fill(ALICE, bot)
    worker = inbox_worker(task_db, clock)
    store = PostgresInboxStore(task_db, events)
    waiting = Transition("waiting", "user", "Private question")
    with pytest.raises(RuntimeError, match="rollback"):
        async with task_db.unit_of_work(ALICE) as unit:
            await world.tasks.transition(ALICE, task, waiting, None, clock.now(), work=unit)
            raise RuntimeError("rollback")
    assert await worker.run_once() == 0
    await world.tasks.transition(ALICE, task, waiting, None, clock.now())
    original = PostgresEventLog.append

    async def fail(self, ctx, event, **kwargs):
        if event.type == "notification.changed":
            raise RuntimeError("store interrupted")
        return await original(self, ctx, event, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(PostgresEventLog, "append", fail)
        assert await worker.run_once() == 1
    assert await store.page(ALICE, "inbox", clock.now()) == ([], 0)
    clock.advance(timedelta(seconds=20))
    assert await worker.run_once() == 1 and await worker.run_once() == 0
    (question,), count = await store.page(ALICE, "inbox", clock.now())
    assert count == 1 and question.kind == "task.waiting" and question.source.bot_id == bot
    assert "Private" not in question.model_dump_json()
    await world.tasks.transition(ALICE, task, Transition("running"), None, clock.now())
    await world.tasks.transition(
        ALICE, task, Transition("waiting", "approval", "A separate card"), None, clock.now()
    )
    assert await worker.run_once() == 1
    assert (await store.get(ALICE, question.id)).read_at
    assert await store.page(ALICE, "unread", clock.now()) == ([], 0)
    await world.tasks.transition(ALICE, task, Transition("running"), None, clock.now())
    await world.tasks.transition(ALICE, task, waiting, None, clock.now())
    assert await worker.run_once() == 1
    (current,), count = await store.page(ALICE, "unread", clock.now())
    assert count == 1 and current.source.event_id > question.source.event_id
    await store.resolve(ALICE, current.key, clock.now(), through_event=question.source.event_id)
    assert (await store.get(ALICE, current.id)).read_at is None
    await world.tasks.transition(ALICE, task, Transition("running"), None, clock.now())
    await world.tasks.transition(ALICE, task, Transition("failed"), None, clock.now())
    assert await worker.run_once() == 2
    (failure,), count = await store.page(ALICE, "unread", clock.now())
    assert count == 1 and failure.kind == "task.failed" and failure.source.task_id == task
    assert (await store.get(ALICE, question.id)).read_at
    assert await store.page(BOB, "inbox", clock.now()) == ([], 0)


@pytest.mark.integration
async def test_approval_delivery_is_fenced_and_decisions_close_the_inbox(access_db, cleanup):
    access_db.inbox_enabled = True
    clock = FakeClock(SystemClock().now())
    access = PostgresDeviceAccessStore(access_db)
    store = PostgresInboxStore(access_db, PostgresEventLog(access_db, clock))
    approval = await access.request(
        DEVICE_OWNER,
        ApprovalDraft(UUID(int=411), LAPTOP, BOT, "files.read", "/private"),
        clock.now(),
    )
    queue = PostgresJobQueue(access_db, kinds=(DELIVER,))
    (expired,) = await queue.claim("interactive", 1, 5, clock.now())
    assert "/private" not in str(expired.payload)
    clock.advance(timedelta(seconds=6))
    worker = inbox_worker(access_db, clock)
    assert await worker.run_once() == 1
    (row,), count = await store.page(DEVICE_OWNER, "inbox", clock.now())
    assert (
        count == 1
        and row.source.approval_id == approval.id
        and "/private" not in row.model_dump_json()
    )
    detail = await read_action(access_db, clock, DEVICE_OWNER, row.id)
    assert detail.json()["approval"]["path"] == "/private"
    assert await store.deliver(DEVICE_OWNER, row, job=expired) is None
    assert (await store.get(DEVICE_OWNER, row.id)).count == 1
    await access.decide(DEVICE_OWNER, approval.id, False, False, UUID(int=412), clock.now())
    assert await worker.run_once() == 1
    assert (await store.page(DEVICE_OWNER, "unread", clock.now())) == ([], 0)
    assert (await read_action(access_db, clock, DEVICE_OWNER, row.id)).status_code == 404


@pytest.mark.integration
async def test_http_ws_and_token_contract(migrated_database, users, cleanup, tmp_path):
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, documents=True) as server,
    ):
        base, app = server
        url = base + "/v1/notifications"
        prefs = base + "/v1/notification-settings"
        assert (await http.get(url)).status_code == 401
        assert (await http.get(url + "/tasks")).status_code == 401
        anon_item = f"{url}/{UUID(int=401)}"
        assert (await http.get(anon_item + "/action")).status_code == 401
        assert (await http.get(prefs)).status_code == 401
        assert (await http.put(prefs, json={"version": 0})).status_code == 401
        assert (
            await http.post(url + "/read", json={"ids": [str(UUID(int=401))]})
        ).status_code == 401
        assert (await http.patch(anon_item, json={"action": "read"})).status_code == 401
        owner, other = await _login_users(migrated_database, server, http)
        alice = {"Cookie": owner.cookie}
        write = {**alice, CSRF_HEADER: owner.csrf, "Idempotency-Key": str(UUID(int=12))}
        db = await app.state.databases.get()
        assert db.inbox_enabled
        clock = app.state.inbox_clock
        ctx = TenantContext(next(iter(USERS)))
        service = Attention(
            PostgresInboxStore(db, PostgresEventLog(db, clock)), clock, UUID7Source(clock)
        )
        async with owner.socket() as ws:
            await ws.send(json.dumps({"op": "subscribe", "channels": [{"name": "notifications"}]}))
            await _next(ws, "subscribed")
            row = await service.notify(ctx, intent(3))
            event = await _next(ws, "notification.changed")
            assert event["data"]["payload"] == {"user_id": str(ctx.user_id), "reason": "received"}
        newer = await service.notify(ctx, intent(4))
        about = await http.get(url + "/tasks", headers=alice)
        assert about.json() == [] and "no-store" in about.headers["Cache-Control"]
        item = f"{url}/{row.id}"
        page = await http.get(url, params={"limit": 1}, headers=alice)
        assert page.headers["cache-control"] == "private, no-store"
        assert page.json()["unread_count"] == 2 and page.json()["items"][0]["id"] == str(newer.id)
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                """INSERT INTO public.notifications(owner_kind,owner_id,id,kind,priority,
                title,body,link,source,delivered,created_at,updated_at,read_at)
                SELECT 'user',%s,lpad(to_hex(n),32,'0')::uuid,'task.done','normal','Task completed','',
                  '/inbox','{}','{"in_app":true,"digest":false}',CURRENT_TIMESTAMP-interval '1 day',
                  CURRENT_TIMESTAMP-interval '1 day',CURRENT_TIMESTAMP FROM generate_series(1,1000) n""",
                (ctx.user_id,),
            )
        times = []
        for _ in range(20):
            start = perf_counter()
            listing = await http.get(url, headers=alice)
            times.append((perf_counter() - start) * 1000)
            assert listing.status_code == 200 and listing.json()["unread_count"] == 2
        p95 = sorted(times)[18]
        budget = json.loads(
            (Path(__file__).resolve().parents[2] / "bench/budgets.json").read_text("utf8")
        )
        print(f"inbox list p95 {p95:.1f}ms")
        assert p95 < budget["inbox"]["list_p95_ms"]
        following = await http.get(
            url, params={"cursor": page.json()["next_cursor"]}, headers=alice
        )
        assert following.json()["items"][0]["id"] == str(row.id)
        assert (await http.get(url + "?cursor=oops", headers=alice)).status_code == 422
        assert (await http.get(url, headers={"Cookie": other.cookie})).json()["items"] == []
        assert (await http.patch(item, headers=alice, json={"action": "read"})).status_code == 403
        assert (
            await http.patch(
                item,
                headers={"Cookie": other.cookie, CSRF_HEADER: other.csrf},
                json={"action": "read"},
            )
        ).status_code == 404
        invalid = {"action": "snooze", "snoozed_until": clock.now().isoformat()}
        assert (await http.patch(item, headers=write, json=invalid)).status_code == 422
        write["Idempotency-Key"] = str(UUID(int=15))
        foreign = await service.notify(TenantContext(list(USERS)[1]), intent(9))
        body = {"ids": [str(row.id), str(foreign.id)]}
        mixed = await http.post(url + "/read", headers=write, json=body)
        assert mixed.status_code == 404, mixed.text
        assert (await http.get(url, headers=alice)).json()["unread_count"] == 2
        write["Idempotency-Key"] = str(UUID(int=16))
        for _ in range(2):
            assert (
                await http.post(url + "/read", headers=write, json={"ids": [str(row.id)]})
            ).status_code == 204
        assert (await http.get(url, headers=alice)).json()["unread_count"] == 1
        settings = (await http.get(prefs, headers=alice)).json()
        settings["quiet_hours"].update(enabled=True, time_zone="Asia/Shanghai")
        write["Idempotency-Key"] = str(UUID(int=13))
        saved = await http.put(prefs, headers=write, json=settings)
        assert saved.json()["version"] == 1
        write["Idempotency-Key"] = str(UUID(int=14))
        assert (await http.put(prefs, headers=write, json=settings)).status_code == 409
        settings["quiet_hours"].update(time_zone="Invalid/Zone")
        assert (await http.put(prefs, headers=write, json=settings)).status_code == 422
        stepped = await http.post(
            base + "/v1/auth/step-up",
            json={"password": PASSWORD},
            headers={**alice, CSRF_HEADER: owner.csrf},
        )
        assert stepped.status_code == 204
        owner.csrf = stepped.headers[CSRF_HEADER]
        if cookies := stepped.headers.get_list("set-cookie"):
            owner.cookie = "; ".join(value.split(";", 1)[0] for value in cookies)
        for op, expected in (("events.read", 403), ("notifications.read", 200)):
            issued = await owner.post(
                "/v1/tokens",
                {
                    "name": op,
                    "expires_at": (clock.now() + timedelta(minutes=10)).isoformat(),
                    "grants": [{"scope_pattern": f"user:{ctx.user_id}", "ops": [op]}],
                },
            )
            headers = {"Authorization": "Bearer " + issued["token"]}
            async with connect(
                base.replace("http://", "ws://") + "/v1/ws",
                subprotocols=["mantle.v1", "bearer." + issued["token"]],
                proxy=None,
            ) as socket:
                await socket.send(
                    json.dumps({"op": "subscribe", "channels": [{"name": "notifications"}]})
                )
                if expected == 200:
                    assert (await _next(socket, "subscribed"))["ch"] == "notifications"
                else:
                    assert (await _next(socket, "error"))["code"] == "not_found"
            async with AsyncClient(trust_env=False) as agent:
                assert (await agent.get(url, headers=headers)).status_code == expected
                assert (await agent.get(item + "/action", headers=headers)).status_code == 401
                assert (await agent.get(url + "/tasks", headers=headers)).status_code == 401
                assert (await agent.get(prefs, headers=headers)).status_code == 401
                assert (
                    await agent.put(prefs, headers=headers, json={"version": 0})
                ).status_code == 401
                assert (
                    await agent.patch(item, headers=headers, json={"action": "unread"})
                ).status_code == (204 if expected == 200 else 403)


@pytest.mark.integration
@pytest.mark.parametrize("withdraw", [True, False])
async def test_question_reloads_private_details_until_answered(
    migrated_database, users, cleanup, tmp_path, withdraw
):
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, documents=True) as server,
    ):
        base, app = server
        owner, other = await _login_users(migrated_database, server, http)
        db = await app.state.databases.get()
        clock = FakeClock(SystemClock().now())
        ctx = TenantContext(next(iter(USERS)))
        events = PostgresEventLog(db, clock)
        world = World(PostgresTaskStore(db, events), PostgresBotStore(db, events), events, clock)
        bot = await world.bot(ctx, "alerts")
        chats = PostgresConversationStore(db, events)
        chat = await chats.create(
            ctx,
            ConversationDraft(world.id(), "direct", f"user:{ctx.user_id}", bot_ids=(bot,)),
            clock.now(),
        )
        original = await chats.post(
            ctx,
            MessageDraft(
                world.id(),
                chat.id,
                "user",
                ctx.user_id,
                "user",
                [{"type": "text", "text": "Private request"}],
                "Private request",
            ),
            clock.now(),
        )
        choice = {
            "type": "choice",
            "prompt": "Private question",
            "question_id": str(original.id),
            "options": [{"id": "new", "label": "New"}],
        }
        message = await chats.post(
            ctx,
            MessageDraft(
                world.id(),
                chat.id,
                "bot",
                bot,
                "assistant",
                [choice],
                "Private question",
                reply_to=original.id,
                provenance={"routing": "ask"},
            ),
            clock.now(),
        )
        worker = inbox_worker(db, clock)
        assert await worker.run_once() == 1
        store = PostgresInboxStore(db, events)
        (row,), count = await store.page(ctx, "unread", clock.now())
        assert (
            count == 1
            and row.source.message_id == message.id
            and "Private" not in row.model_dump_json()
        )
        action = f"{base}/v1/notifications/{row.id}/action"
        assert (await http.get(action, headers={"Cookie": other.cookie})).status_code == 404
        details = await http.get(action, headers={"Cookie": owner.cookie})
        assert details.json()["question"]["content"] == [choice]
        if withdraw:
            await chats.redact(ctx, original.id, clock.now())
            assert (await http.get(action, headers={"Cookie": owner.cookie})).status_code == 404
        reply = await http.post(
            f"{base}/v1/messages/{message.id}/choose",
            headers={"Cookie": owner.cookie, CSRF_HEADER: owner.csrf},
            json={"option_id": "new"},
        )
        assert reply.status_code == (409 if withdraw else 202), reply.text
        assert (await http.get(action, headers={"Cookie": owner.cookie})).status_code == 404
        clock.advance(timedelta(seconds=20))
        assert await worker.run_once() >= 1
        assert (await store.get(ctx, row.id)).read_at is not None


async def test_unread_task_notices_say_what_they_are_about(inbox):
    service, clock = inbox
    store, now = service.store, clock.now()
    if isinstance(store, InMemoryInboxStore):
        task_id = UUID(int=71)
        store.task_text[ALICE.user_id, task_id] = NoticeTask(
            notice_id=task_id,
            title="Rerun seed 3",
            scope_id=None,
            conversation_id=UUID(int=72),
            conversation_title="Lab",
            waiting_reason=None,
            message_id=UUID(int=73),
            text="Seed 3 is done.",
        )
    else:
        db, events = store._db, store._events
        world = World(PostgresTaskStore(db, events), PostgresBotStore(db, events), events, clock)
        bot = await world.bot(ALICE, "about")
        chats = PostgresConversationStore(db, events)
        chat = await chats.create(
            ALICE,
            ConversationDraft(
                world.id(), "direct", f"user:{ALICE.user_id}", title="Lab", bot_ids=(bot,)
            ),
            now,
        )
        draft = TaskDraft(
            world.id(), bot, "Rerun seed 3", {"kind": "user"}, conversation_id=chat.id
        )
        await world.tasks.create(ALICE, draft, now)
        task_id = draft.id
        for text in ("Starting.", "Seed 3 is done." + "x" * 900):
            await chats.post(
                ALICE,
                MessageDraft(
                    world.id(),
                    chat.id,
                    "bot",
                    bot,
                    "assistant",
                    [{"type": "text", "text": text}],
                    text,
                    task_id=task_id,
                ),
                now,
            )
    about = intent().model_copy(update={"source": NoticeSource(task_id=task_id)})
    row = await service.notify(ALICE, about)
    # The same task id under another owner reveals nothing.
    await service.notify(BOB, about)
    (found,) = await store.tasks(ALICE, now)
    assert (found.notice_id, found.title, found.conversation_title) == (
        row.id,
        "Rerun seed 3",
        "Lab",
    )
    assert found.text.startswith("Seed 3 is done.") and len(found.text) <= NOTICE_TEXT
    assert found.message_id and found.conversation_id
    assert await store.tasks(BOB, now) == []
    await store.change(ALICE, [row.id], "read", now)
    assert await store.tasks(ALICE, now) == []


@pytest.mark.integration
async def test_old_job_cannot_recreate_a_read_notice_for_a_later_wait(task_db, cleanup):
    clock = FakeClock(SystemClock().now())
    task_db.inbox_enabled = True
    events = PostgresEventLog(task_db, clock)
    world = World(
        PostgresTaskStore(task_db, events), PostgresBotStore(task_db, events), events, clock
    )
    bot = await world.bot(ALICE, "again")
    task = await world.task(ALICE, bot, "Private task")
    await TaskService(world.tasks, clock, world.id).fill(ALICE, bot)
    store = PostgresInboxStore(task_db, events)
    worker = inbox_worker(task_db, clock)
    wait = Transition("waiting", "user", "Needs feedback")
    await world.tasks.transition(ALICE, task, wait, None, clock.now())
    queue = PostgresJobQueue(task_db, kinds=(DELIVER,))
    (late,) = await queue.claim("interactive", 1, 30, clock.now())
    assert await queue.fail(late, "interrupted", clock.now() + timedelta(seconds=20), clock.now())
    await world.tasks.transition(ALICE, task, Transition("running"), None, clock.now())
    await world.tasks.transition(ALICE, task, wait, None, clock.now())
    assert await worker.run_once() == 2
    (newer,), _ = await store.page(ALICE, "inbox", clock.now())
    await store.change(ALICE, [newer.id], "read", clock.now())
    clock.advance(timedelta(seconds=25))
    assert await worker.run_once() == 1 and await worker.run_once() == 0
    rows, unread = await store.page(ALICE, "inbox", clock.now())
    assert unread == 0 and len(rows) == 1 and rows[0].id == newer.id
