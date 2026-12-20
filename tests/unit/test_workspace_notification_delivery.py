"""Workspace overrides narrow only verified destinations, including on a queued retry."""

from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from mantle.attention.service import Attention
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.tenancy import TenantContext
from mantle.substrate import channel_queue
from mantle.substrate.channels import PostgresChannelStore
from mantle.substrate.channels_fakes import InMemoryChannelStore
from mantle.substrate.channels_protocol import Channel, ExternalRoute, NewChannel, send_job
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.inbox_fakes import InMemoryInboxStore
from mantle.substrate.inbox_protocol import (
    Intent,
    NoticeSource,
    Preferences,
    QuietHours,
    WorkspaceNotifications,
)
from mantle.substrate.jobs_protocol import Job

ME = TenantContext(UUID(int=70))
BOT = UUID(int=71)
KEY = UUID(int=72)
SCOPE = f"user:{ME.user_id}/domain:research"
SAMPLE = Intent(
    kind="task.failed",
    priority="normal",
    title="Failed",
    body="",
    source=NoticeSource(bot_id=BOT, task_id=UUID(int=73)),
)
NIGHT = {"start": "21:30", "end": "06:30", "tz": "UTC"}


def inbox(clock):
    return Attention(
        InMemoryInboxStore(InMemoryEventLog(clock)), clock, UUID7Source(clock), external=True
    )


@pytest.mark.parametrize(
    ("priority", "policy", "zone", "delay"),
    [
        ("normal", "normal", "UTC", 390),
        ("normal", "normal", "Asia/Shanghai", None),
        ("normal", "quiet", "UTC", 480),
        ("urgent", "normal", "UTC", None),
    ],
)
async def test_workspace_quiet_hours_and_bot_policy(priority, policy, zone, delay):
    clock = FakeClock()
    service = inbox(clock)
    await service.store.save(ME, Preferences(version=0, quiet_hours=QuietHours(enabled=True)))
    service.store.routes[ME.user_id, SAMPLE.source] = WorkspaceNotifications.parse(
        {"notify.quiet_hours": {**NIGHT, "tz": zone}, "notify.channels": []}
    )
    notice = await service.notify(
        ME, SAMPLE.model_copy(update={"priority": priority}), night_policy=policy
    )
    assert notice.delivered.in_app
    assert notice.snoozed_until == (clock.now() + timedelta(minutes=delay) if delay else None)
    other = await service.notify(TenantContext(UUID(int=74)), SAMPLE)
    assert other.snoozed_until is None


def verified(now):
    return Channel(
        id=KEY,
        kind="email",
        name="Lab",
        minimum="normal",
        enabled=True,
        verified_at=now,
        version=2,
        requested_at=now,
        last_attempt=None,
        last_result=None,
    )


async def test_channel_ids_intersect_bot_rules_minimum_and_verification():
    clock = FakeClock()
    channel = verified(clock.now())
    notice = await inbox(clock).notify(ME, SAMPLE)
    assert ExternalRoute().allows(channel, notice)
    settings = WorkspaceNotifications.parse({"notify.channels": [str(KEY)]})
    route = ExternalRoute(settings, frozenset({"email"}))
    assert route.allows(channel, notice)
    assert not ExternalRoute(settings, frozenset({"webhook"})).allows(channel, notice)
    for update in (
        {"minimum": "high"},
        {"id": UUID(int=75)},
        {"enabled": False},
        {"verified_at": None},
    ):
        assert not route.allows(channel.model_copy(update=update), notice)
    urgent = notice.model_copy(update={"priority": "urgent"})
    for values in ([], [str(UUID(int=75))], [False, "bad"], str(KEY), None):
        settings = WorkspaceNotifications.parse({"notify.channels": values})
        assert not ExternalRoute(settings).allows(channel, urgent)


def lease(draft, now):
    return Job(
        1,
        draft.lane,
        draft.kind,
        draft.owner_id,
        draft.payload,
        0,
        draft.run_after,
        1,
        draft.max_attempts,
        draft.idempotency_key,
        now + timedelta(seconds=30),
        None,
        now,
        None,
    )


async def test_retry_respects_revocation_and_quiet_without_suppressing_urgent():
    clock = FakeClock()
    now = clock.now()
    store = InMemoryChannelStore()
    body = NewChannel.model_validate(
        {"name": "Lab", "kind": "email", "destination": {"address": "lab@example.test"}}
    )
    row = await store.create(ME, KEY, body, now)
    verification = await store.prepare(ME, lease(store.jobs.pop(), now), now)
    channel = await store.verify(ME, KEY, verification.code, now)
    notice = await inbox(clock).notify(ME, SAMPLE)
    notice.delivered.external[str(row.id)] = "retrying"
    key = ME.user_id, notice.id
    store.notices[key] = notice
    job = lease(send_job(ME.user_id, channel, now, notice.id), now)
    store.routes[key] = ExternalRoute(WorkspaceNotifications(channels=frozenset()))
    assert await store.prepare(ME, job, now) is None
    assert not store.jobs
    store.routes[key] = ExternalRoute(WorkspaceNotifications.parse({"notify.quiet_hours": NIGHT}))
    assert await store.prepare(ME, job, now) is None
    assert store.jobs.pop().run_after == now + timedelta(hours=6, minutes=30)
    store.notices[key] = notice.model_copy(update={"priority": "urgent"})
    assert (await store.prepare(ME, job, now)).notice == store.notices[key]
    store.notices[key] = store.notices[key].model_copy(
        update={"snoozed_until": now + timedelta(hours=1)}
    )
    assert await store.prepare(ME, job, now) is None
    assert store.jobs.pop().run_after == now + timedelta(hours=1)


async def test_queue_and_dispatch_resolve_tenant_task_again_before_credentials(monkeypatch):
    clock = FakeClock()
    now = clock.now()
    channel = verified(now).model_dump()
    scope = {"scope_id": SCOPE}
    conn = SimpleNamespace(
        fetchrow=AsyncMock(return_value=scope),
        fetchval=AsyncMock(return_value={"task.failed": {"normal": ["email"]}}),
        fetch=AsyncMock(return_value=[channel, {**channel, "id": UUID(int=76)}]),
    )
    unit = SimpleNamespace(tenant=ME, connection_for=lambda db, ctx: conn)
    db = SimpleNamespace(channels_enabled=True, unit_of_work=lambda ctx: nullcontext(unit))
    settings = AsyncMock(return_value={"notify.channels": [str(KEY)]})
    queue = SimpleNamespace(enqueue=AsyncMock())
    monkeypatch.setattr(
        channel_queue,
        "PostgresWorkspaceStore",
        lambda db: SimpleNamespace(settings_for_bot=settings),
    )
    monkeypatch.setattr(channel_queue, "PostgresJobQueue", lambda db: queue)
    notice = await inbox(clock).notify(ME, SAMPLE)
    queued = await channel_queue.queue_channels(db, unit, ME.user_id, notice)
    assert queued.delivered.external == {str(KEY): "queued"}
    settings.assert_awaited_once_with(ME, BOT, SCOPE, work=unit)
    queue.enqueue.assert_awaited_once()
    job = lease(queue.enqueue.await_args.args[0], now)
    queue.enqueue.reset_mock()
    store = PostgresChannelStore(db, InMemoryEventLog(clock))
    store.queue = queue
    store._key = AsyncMock(side_effect=AssertionError("Unexpected credential access"))
    policy = {"quiet_hours": QuietHours().model_dump()}
    for override in ({"notify.channels": []}, {"notify.quiet_hours": NIGHT}):
        conn.fetchrow.side_effect = [channel, queued.model_dump(), policy, scope]
        settings.return_value = override
        settings.reset_mock()
        assert await store.prepare(ME, job, now) is None
        settings.assert_awaited_once_with(ME, BOT, SCOPE, work=unit)
    queue.enqueue.assert_awaited_once()
    assert queue.enqueue.await_args.args[0].run_after == now + timedelta(hours=6, minutes=30)
    store._key.assert_not_awaited()


@pytest.mark.parametrize(
    ("source", "scoped_bot"),
    [
        (NoticeSource(trigger_id=UUID(int=81)), BOT),
        (NoticeSource(question_id=UUID(int=82)), None),
        (NoticeSource(research_firing_id=UUID(int=83)), None),
        (NoticeSource(task_id=UUID(int=84), approval_id=UUID(int=85), bot_id=BOT), BOT),
        (NoticeSource(conversation_id=UUID(int=86), message_id=UUID(int=87), bot_id=BOT), BOT),
    ],
)
async def test_deleted_source_never_falls_back_to_all_destinations(monkeypatch, source, scoped_bot):
    settings = {"notify.channels": [str(KEY)]}
    lookup = AsyncMock(return_value=settings)
    monkeypatch.setattr(
        channel_queue, "PostgresWorkspaceStore", lambda db: SimpleNamespace(settings_for_bot=lookup)
    )
    conn = SimpleNamespace(
        fetchrow=AsyncMock(return_value={"bot_id": BOT, "scope_id": SCOPE, "settings": settings}),
        fetchval=AsyncMock(return_value=SCOPE),
    )
    unit = SimpleNamespace(tenant=ME, connection_for=lambda db, ctx: conn)
    db = object()
    assert await channel_queue.notification_scope(db, unit, source) == (
        scoped_bot,
        WorkspaceNotifications(channels=frozenset({str(KEY)})),
    )
    if scoped_bot:
        lookup.assert_awaited_once_with(ME, BOT, SCOPE, work=unit)
    else:
        lookup.assert_not_awaited()
    query = conn.fetchval if source.conversation_id else conn.fetchrow
    assert query.await_args.args[1] == ME.user_id
    lookup.reset_mock()
    query.return_value = None
    assert await channel_queue.notification_scope(db, unit, source) == (
        None,
        WorkspaceNotifications(channels=frozenset()),
    )
    lookup.assert_not_awaited()
