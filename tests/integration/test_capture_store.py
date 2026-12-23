"""Capture store contract: the same cases against the fake and PostgreSQL (0054)."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.core.tenancy import TenantContext
from mantle.substrate.captures import PostgresCaptureStore
from mantle.substrate.captures_fakes import InMemoryCaptureStore
from mantle.substrate.captures_protocol import (
    Capture,
    CaptureConflict,
    CaptureNotFound,
    CaptureSource,
    CaptureStore,
    InvalidCapture,
    RouteRule,
    RuleMatch,
)
from mantle.substrate.database import Database

ME = TenantContext(OWNER)
THEM = TenantContext(STRANGER)
NOW = datetime(2026, 12, 19, 2, tzinfo=UTC)


def uid(n: int) -> UUID:
    return UUID(int=0x01900000_0000_7000_8000_000000000000 + 54_000 + n)


def capture(n: int, key: str = "") -> Capture:
    return Capture(
        uid(n),
        "todo",
        f"交台账 {n}",
        {"title": f"交台账 {n}", "priority": 2},
        CaptureSource("conversation", "c-1", "和研究伙伴的对话"),
        quote="对了，周五要交台账",
        dedupe_key=key or f"k{n}",
    )


@pytest.fixture
async def capture_db(
    group_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    try:
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for sql in (
                "DELETE FROM public.daily_captures WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.daily_route_rules WHERE owner_id=ANY(%s::uuid[])",
            ):
                conn.execute(sql, ([OWNER, STRANGER],))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> CaptureStore:
    if request.param == "postgres":
        return PostgresCaptureStore(request.getfixturevalue("capture_db"))
    return InMemoryCaptureStore()


async def test_add_dedupe_list_and_isolation(store: CaptureStore) -> None:
    first = await store.add_capture(ME, capture(1, "same"), NOW)
    assert first.state == "pending" and first.version == 1
    assert first.expires_at == NOW + timedelta(days=30)
    assert first.source.label == "和研究伙伴的对话" and first.quote == "对了，周五要交台账"
    # A second pending capture with the same key returns the first one.
    again = await store.add_capture(ME, capture(2, "same"), NOW + timedelta(minutes=1))
    assert again.id == first.id
    await store.add_capture(ME, capture(3), NOW + timedelta(minutes=2))
    assert [c.id for c in await store.captures(ME, NOW)] == [uid(3), uid(1)]
    assert await store.pending_count(ME, NOW) == 2
    # Another account sees nothing and cannot read or decide the capture.
    assert await store.captures(THEM, NOW) == []
    assert await store.pending_count(THEM, NOW) == 0
    with pytest.raises(CaptureNotFound):
        await store.get_capture(THEM, uid(1), NOW)
    with pytest.raises(CaptureNotFound):
        await store.decide(THEM, uid(1), "dismissed", NOW, expected=1)


async def test_decide_versions_and_reopen(store: CaptureStore) -> None:
    await store.add_capture(ME, capture(10), NOW)
    claimed = await store.decide(ME, uid(10), "accepted", NOW, expected=1, proposal={"title": "x"})
    assert (
        claimed.state == "accepted" and claimed.version == 2 and claimed.proposal == {"title": "x"}
    )
    with pytest.raises(CaptureConflict) as stale:
        await store.decide(ME, uid(10), "dismissed", NOW, expected=1)
    assert stale.value.current == 2 and stale.value.state == "accepted"
    done = await store.decide(
        ME, uid(10), "accepted", NOW, expected=2, result={"kind": "todo", "id": "t"}
    )
    assert done.result == {"kind": "todo", "id": "t"} and done.decided_by == "user"
    reopened = await store.decide(ME, uid(10), "pending", NOW, expected=3)
    assert reopened.state == "pending" and reopened.result is None and reopened.decided_at is None
    assert [c.id for c in await store.captures(ME, NOW, states=("accepted",))] == []


async def test_expiry_is_reported_and_frees_the_key(store: CaptureStore) -> None:
    old = await store.add_capture(ME, capture(20, "late"), NOW)
    later = NOW + timedelta(days=31)
    assert (await store.get_capture(ME, old.id, later)).state == "expired"
    assert await store.captures(ME, later) == []
    assert [c.id for c in await store.captures(ME, later, states=("expired",))] == [old.id]
    fresh = await store.add_capture(ME, capture(21, "late"), later)
    assert fresh.id == uid(21)


async def test_validation(store: CaptureStore) -> None:
    with pytest.raises(InvalidCapture):
        await store.add_capture(ME, replace(capture(30), text=" "), NOW)
    with pytest.raises(InvalidCapture):
        await store.add_capture(ME, Capture(uid(31), "todo", "x", {}, dedupe_key="x" * 201), NOW)


async def test_rules_builtins_and_isolation(store: CaptureStore) -> None:
    builtin = await store.save_rule(
        ME,
        RouteRule(
            uid(40), RuleMatch(source_kind="conversation"), "auto_accept", builtin="explicit_note"
        ),
        NOW,
    )
    with pytest.raises(CaptureConflict):
        await store.save_rule(
            ME, RouteRule(uid(41), RuleMatch(), "auto_accept", builtin="explicit_note"), NOW
        )
    mine = await store.save_rule(ME, RouteRule(uid(42), RuleMatch(kind="todo"), "ignore"), NOW)
    assert [r.id for r in await store.rules(ME)] == [builtin.id, mine.id]
    # User rules may not auto-accept events or memory, or anything without a kind.
    for match in (RuleMatch(kind="event"), RuleMatch(kind="memory"), RuleMatch()):
        with pytest.raises(InvalidCapture):
            await store.save_rule(ME, RouteRule(uid(43), match, "auto_accept"), NOW)
    with pytest.raises(InvalidCapture):
        await store.delete_rule(ME, builtin.id)
    off = await store.save_rule(
        ME,
        RouteRule(builtin.id, builtin.match, "auto_accept", builtin="explicit_note", enabled=False),
        NOW,
        expected=1,
    )
    assert not off.enabled and off.version == 2
    await store.hit_rule(ME, mine.id, NOW)
    assert next(r for r in await store.rules(ME) if r.id == mine.id).hits == 1
    assert await store.rules(THEM) == []
    for attempt in (
        store.delete_rule(THEM, mine.id),
        store.hit_rule(THEM, mine.id, NOW),
        store.save_rule(THEM, RouteRule(mine.id, mine.match, "suggest"), NOW, expected=1),
    ):
        with pytest.raises(CaptureNotFound):
            await attempt
    await store.delete_rule(ME, mine.id)
    assert [r.id for r in await store.rules(ME)] == [builtin.id]


async def test_rule_delete_uses_current_version(store: CaptureStore) -> None:
    mine = await store.save_rule(ME, RouteRule(uid(42), RuleMatch(kind="todo"), "ignore"), NOW)
    updated = await store.save_rule(ME, replace(mine, enabled=False), NOW, expected=mine.version)
    with pytest.raises(CaptureConflict):
        await store.delete_rule(ME, mine.id, expected=mine.version)
    with pytest.raises(CaptureNotFound):
        await store.delete_rule(THEM, mine.id, expected=updated.version)
    assert updated in await store.rules(ME)
    await store.delete_rule(ME, mine.id, expected=updated.version)
    assert await store.rules(ME) == []


async def test_concurrent_decisions_have_one_winner(store: CaptureStore) -> None:
    await store.add_capture(ME, capture(50), NOW)
    outcomes = await asyncio.gather(
        *(store.decide(ME, uid(50), "accepted", NOW, expected=1) for _ in range(5)),
        return_exceptions=True,
    )
    assert sum(1 for o in outcomes if isinstance(o, Capture)) == 1
    assert all(isinstance(o, (Capture, CaptureConflict)) for o in outcomes)
