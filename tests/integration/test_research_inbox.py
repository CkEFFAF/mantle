"""Research rules signal the private inbox through identifier-only, atomic jobs."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import group_db as group_db
from test_research_store import ME, SCOPE, THEM, uid

from mantle.attention.service import Attention
from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.inbox import PostgresInboxStore
from mantle.substrate.inbox_delivery import schedule_notice
from mantle.substrate.inbox_fakes import InMemoryInboxStore
from mantle.substrate.inbox_protocol import Channels, Intent, NoticeSource, Preferences
from mantle.substrate.research_auto import PostgresAutoStore
from mantle.substrate.research_auto_protocol import AutoNotFound, AutoRule, Firing
from mantle.worker import inbox_worker


@pytest.fixture
async def notice_db(group_db: Database, migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    group_db.inbox_enabled = True
    try:
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for statement in (
                "DELETE FROM public.research_auto_rules WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.notifications WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.notification_settings WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM admin.jobs WHERE owner_id=ANY(%s::uuid[]) AND kind='notification.deliver'",
            ):
                conn.execute(statement, ([ME.user_id, THEM.user_id],))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def inbox(request: pytest.FixtureRequest) -> Attention:
    clock = FakeClock(SystemClock().now())
    if request.param == "postgres":
        db = request.getfixturevalue("notice_db")
        return Attention(
            PostgresInboxStore(db, PostgresEventLog(db, clock)), clock, UUID7Source(clock)
        )
    return Attention(InMemoryInboxStore(InMemoryEventLog(clock)), clock, UUID7Source(clock))


async def test_firing_is_the_private_notification_key(inbox: Attention) -> None:
    notice = Intent(
        kind="research.notice",
        priority="normal",
        title="Research update",
        body="",
        source=NoticeSource(research_firing_id=uid(100)),
    )
    one = await inbox.notify(ME, notice)
    other = await inbox.notify(
        ME, notice.model_copy(update={"source": NoticeSource(research_firing_id=uid(101))})
    )
    assert one and other and one.key == f"research.notice:{uid(100)}"
    assert other.id != one.id and one.link == "/inbox"
    assert await inbox.store.page(THEM, "inbox", inbox.clock.now()) == ([], 0)
    assert (await inbox.store.page(ME, "inbox", inbox.clock.now()))[1] == 2


def queued(database: DatabaseUrls) -> list[dict[str, str]]:
    with psycopg.connect(psycopg_url(database.admin)) as conn:
        return [
            row[0]
            for row in conn.execute(
                "SELECT payload FROM admin.jobs WHERE owner_id=%s AND kind='notification.deliver' ORDER BY id",
                (ME.user_id,),
            )
        ]


RULE = AutoRule(uid(110), SCOPE, "Alert", {"kind": "exp.run.error"}, ({"do": "notify"},))
PENDING = Firing(uid(111), RULE.id, uid(112), "same-event", "failed", ({"interrupted": True},))
DONE = replace(
    PENDING,
    outcome="done",
    actions=(
        {"do": "notify", "ok": True, "text": "private-experiment-data"},
        {"do": "propose_baseline", "ok": True},
    ),
)


@pytest.mark.integration
async def test_completion_and_inbox_job_commit_together(
    notice_db: Database, migrated_database: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = FakeClock(SystemClock().now())
    auto = PostgresAutoStore(notice_db)
    await auto.save_rule(ME, RULE, clock.now())
    reserved = await auto.record(ME, PENDING, clock.now())
    assert reserved and not queued(migrated_database)
    with pytest.raises(AutoNotFound):
        await auto.finish_firing(THEM, DONE)

    async def fail(*args: object, **kwargs: object) -> None:
        raise RuntimeError("queue unavailable")

    with monkeypatch.context() as patch:
        patch.setattr("mantle.substrate.research_auto.schedule_notice", fail)
        with pytest.raises(RuntimeError, match="queue unavailable"):
            await auto.finish_firing(ME, DONE)
    assert await auto.firings(ME) == [reserved]
    assert not queued(migrated_database)
    completed = await asyncio.gather(
        auto.finish_firing(ME, DONE), auto.finish_firing(ME, DONE), return_exceptions=True
    )
    assert sum(isinstance(value, Firing) for value in completed) == 1
    assert sum(isinstance(value, AutoNotFound) for value in completed) == 1
    assert queued(migrated_database) == [{"source": "research", "target": str(DONE.id)}]
    assert await auto.record(ME, replace(PENDING, id=uid(113)), clock.now()) is None
    async with notice_db.unit_of_work(THEM) as unit:
        await schedule_notice(notice_db, unit, clock.now(), "research", DONE.id)
    worker = inbox_worker(notice_db, clock)
    await worker.run_once()
    assert await worker.run_once() == 0
    store = PostgresInboxStore(notice_db, PostgresEventLog(notice_db, clock))
    [item], count = await store.page(ME, "inbox", clock.now())
    assert count == item.count == 1
    assert item.kind == "research.notice" and item.source == NoticeSource(
        research_firing_id=DONE.id
    )
    assert "private-experiment-data" not in item.model_dump_json()
    assert await store.page(THEM, "inbox", clock.now()) == ([], 0)


@pytest.mark.integration
async def test_only_successful_and_still_visible_notifications_are_delivered(
    notice_db: Database, migrated_database: DatabaseUrls
) -> None:
    clock = FakeClock(SystemClock().now())
    auto = PostgresAutoStore(notice_db)
    await auto.save_rule(ME, RULE, clock.now())
    for n, (outcome, actions) in enumerate(
        (
            ("failed", DONE.actions),
            ("dry_run", DONE.actions),
            ("skipped_limit", DONE.actions),
            ("skipped_cooldown", DONE.actions),
            ("done", ({"do": "notify", "ok": False},)),
            ("done", ({"do": "requeue", "ok": True},)),
            ("done", ({"do": "notify", "ok": "true"},)),
        )
    ):
        reserved = replace(PENDING, id=uid(130 + n), dedupe_key=str(n))
        await auto.record(ME, reserved, clock.now())
        await auto.finish_firing(ME, replace(reserved, outcome=outcome, actions=actions))
    assert not queued(migrated_database)
    await auto.record(ME, PENDING, clock.now())
    await auto.finish_firing(ME, replace(DONE, actions=({"do": "propose_baseline", "ok": True},)))
    assert queued(migrated_database) == [{"source": "research", "target": str(DONE.id)}]
    await auto.delete_rule(ME, RULE.id)
    assert await inbox_worker(notice_db, clock).run_once() == 1
    store = PostgresInboxStore(notice_db, PostgresEventLog(notice_db, clock))
    assert await store.page(ME, "inbox", clock.now()) == ([], 0)


@pytest.mark.integration
async def test_explicit_rule_notifications_follow_inbox_preferences(
    notice_db: Database, migrated_database: DatabaseUrls
) -> None:
    clock = FakeClock(SystemClock().now())
    auto = PostgresAutoStore(notice_db)
    await auto.save_rule(ME, RULE, clock.now())
    notice_db.inbox_enabled = False
    await auto.record(ME, PENDING, clock.now())
    await auto.finish_firing(ME, DONE)
    assert not queued(migrated_database)
    notice_db.inbox_enabled = True
    inbox = PostgresInboxStore(notice_db, PostgresEventLog(notice_db, clock))
    await inbox.save(ME, Preferences(version=0, channels=Channels(minimum="high")))
    for i, action in enumerate(("notify", "propose_baseline")):
        draft = replace(PENDING, id=uid(151 + i), dedupe_key=action)
        await auto.record(ME, draft, clock.now())
        await auto.finish_firing(
            ME,
            replace(draft, outcome="needs_approval", actions=({"do": action, "ok": True},)),
        )
    assert len(queued(migrated_database)) == 2
    await inbox_worker(notice_db, clock).run_once()
    assert await inbox.page(ME, "inbox", clock.now()) == ([], 0)
    digest, count = await inbox.page(ME, "digest", clock.now())
    assert count == 0
    assert {item.source.research_firing_id for item in digest} == {uid(151), uid(152)}


@pytest.mark.integration
async def test_skipped_baseline_proposal_does_not_notify_even_for_a_preexisting_job(
    notice_db: Database, migrated_database: DatabaseUrls
) -> None:
    clock = FakeClock(SystemClock().now())
    auto = PostgresAutoStore(notice_db)
    await auto.save_rule(ME, RULE, clock.now())
    await auto.record(ME, PENDING, clock.now())
    await auto.finish_firing(
        ME,
        replace(DONE, actions=({"do": "propose_baseline", "ok": True, "skipped": "not notable"},)),
    )
    assert not queued(migrated_database)
    async with notice_db.unit_of_work(ME) as unit:
        await schedule_notice(notice_db, unit, clock.now(), "research", DONE.id)
    assert await inbox_worker(notice_db, clock).run_once() == 1
    inbox = PostgresInboxStore(notice_db, PostgresEventLog(notice_db, clock))
    assert await inbox.page(ME, "inbox", clock.now()) == ([], 0)
