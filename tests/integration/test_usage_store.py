"""Run the usage store contract against the fake and PostgreSQL stores."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import EventLog
from mantle.substrate.usage import PostgresUsageStore
from mantle.substrate.usage_fakes import InMemoryUsageStore
from mantle.substrate.usage_protocol import (
    InvalidUsage,
    LimitConflict,
    LimitDraft,
    LimitNotFound,
    QuotaWindow,
    UsageEntry,
    UsageStore,
)

ALICE = UUID(int=2601)
BOB = UUID(int=2602)
ALICE_CTX = TenantContext(ALICE)
BOB_CTX = TenantContext(BOB)
ACCOUNT = UUID(int=2610)
OTHER_ACCOUNT = UUID(int=2611)
BOT = UUID(int=2620)
HOUR = datetime(2026, 11, 2, 9, tzinfo=UTC)


@dataclass(slots=True)
class Stores:
    usage: UsageStore
    events: EventLog
    clock: FakeClock


@pytest.fixture
async def usage_db(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    db = await Database.open(migrated_database.app, min_size=1, max_size=2)
    try:
        yield db
    finally:
        await db.close()
        owners = [ALICE, BOB]
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for table in ("usage_records", "usage_hourly", "quota_windows", "usage_limits"):
                conn.execute(
                    f"DELETE FROM public.{table} WHERE owner_id = ANY(%s::uuid[])",  # noqa: S608
                    (owners,),
                )
            conn.execute("DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])", (owners,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> Stores:
    clock = FakeClock(SystemClock().now())
    if request.param == "postgres":
        db = request.getfixturevalue("usage_db")
        events = PostgresEventLog(db, clock)
        return Stores(PostgresUsageStore(db, events), events, clock)
    memory = InMemoryEventLog(clock)
    return Stores(InMemoryUsageStore(memory), memory, clock)


def _call(minutes: int = 0, **changes: object) -> UsageEntry:
    entry = UsageEntry(
        ts=HOUR + timedelta(minutes=minutes),
        account_id=ACCOUNT,
        account_kind="user",
        model="sim-chat",
        outcome="ok",
        input_tokens=100,
        cached_tokens=40,
        output_tokens=20,
        reasoning_tokens=5,
        cost=Decimal("0.010000"),
        currency="usd",
        bot_id=BOT,
        scope_id=f"user:{ALICE}/notes",
    )
    return replace(entry, **changes)  # type: ignore[arg-type]


async def test_records_roll_up_into_hourly_totals(stores: Stores) -> None:
    usage = stores.usage
    await usage.record(ALICE_CTX, _call())
    await usage.record(ALICE_CTX, _call(30, outcome="error", output_tokens=0))
    await usage.record(
        ALICE_CTX, _call(70, model="sim-reasoner", cost=Decimal("2"), currency="cny")
    )
    await usage.record(ALICE_CTX, _call(5, cost=None, currency=None, account_id=OTHER_ACCOUNT))
    await usage.record(BOB_CTX, _call())

    window = (HOUR, HOUR + timedelta(hours=2))
    (whole,) = await usage.totals(ALICE_CTX, None, *window)
    assert (whole.key, whole.requests, whole.errors) == (None, 4, 1)
    assert (whole.input_tokens, whole.cached_tokens, whole.output_tokens) == (400, 160, 60)
    assert whole.reasoning_tokens == 20
    assert whole.cost == {"usd": Decimal("0.02"), "cny": Decimal("2")}

    by_model = await usage.totals(ALICE_CTX, "model", *window)
    assert [(t.key, t.requests) for t in by_model] == [("sim-chat", 3), ("sim-reasoner", 1)]
    by_provider = await usage.totals(ALICE_CTX, "provider", *window)
    assert {t.key: t.cost for t in by_provider} == {
        str(ACCOUNT): {"usd": Decimal("0.02"), "cny": Decimal("2")},
        str(OTHER_ACCOUNT): {},
    }
    assert [t.key for t in await usage.totals(ALICE_CTX, "bot", *window)] == [str(BOT)]
    assert [t.key for t in await usage.totals(ALICE_CTX, "project", *window)] == [
        f"user:{ALICE}/notes"
    ]
    (other,) = await usage.totals(ALICE_CTX, "model", *window, account_id=OTHER_ACCOUNT)
    assert (other.key, other.requests, other.cost) == ("sim-chat", 1, {})
    first_hour = await usage.totals(ALICE_CTX, None, HOUR, HOUR + timedelta(hours=1))
    assert first_hour[0].requests == 3
    assert await usage.totals(ALICE_CTX, None, HOUR - timedelta(hours=1), HOUR) == []
    (bob,) = await usage.totals(BOB_CTX, None, *window)
    assert bob.requests == 1


async def test_spent_follows_target_and_unit(stores: Stores) -> None:
    usage = stores.usage
    await usage.record(ALICE_CTX, _call())
    await usage.record(ALICE_CTX, _call(10, model="sim-reasoner", bot_id=None))
    await usage.record(ALICE_CTX, _call(20, cost=Decimal("3"), currency="cny"))
    await usage.record(BOB_CTX, _call())
    window = (HOUR, HOUR + timedelta(hours=1))
    assert await usage.spent(ALICE_CTX, {}, "usd", *window) == Decimal("0.02")
    assert await usage.spent(ALICE_CTX, {}, "cny", *window) == Decimal("3")
    assert await usage.spent(ALICE_CTX, {}, "tokens", *window) == 360
    assert await usage.spent(ALICE_CTX, {}, "requests", *window) == 3
    assert await usage.spent(ALICE_CTX, {"bot": str(BOT)}, "requests", *window) == 2
    assert await usage.spent(ALICE_CTX, {"model": "sim-reasoner"}, "usd", *window) == Decimal(
        "0.01"
    )
    assert await usage.spent(ALICE_CTX, {"account": str(OTHER_ACCOUNT)}, "requests", *window) == 0
    project = {"project": f"user:{ALICE}/notes"}
    assert await usage.spent(ALICE_CTX, project, "requests", *window) == 3
    assert await usage.spent(BOB_CTX, {}, "requests", *window) == 1


async def test_newer_window_observations_replace_older_ones(stores: Stores) -> None:
    usage = stores.usage
    now = stores.clock.now()
    window = QuotaWindow(
        ACCOUNT,
        "rolling_5h",
        "provider",
        Decimal(100),
        Decimal(20),
        "percent",
        "ok",
        now + timedelta(hours=3),
        now,
        {"extra_usage": False},
    )
    await usage.observe(ALICE_CTX, [window])
    stale = replace(window, used_value=Decimal(5), observed_at=now - timedelta(minutes=5))
    await usage.observe(ALICE_CTX, [stale])
    newer = replace(window, used_value=Decimal(95), status="near", observed_at=now + timedelta(1))
    balance = replace(window, kind="balance", unit="cny", limit_value=Decimal("24.5"))
    await usage.observe(ALICE_CTX, [newer, balance])
    stored = {w.kind: w for w in await usage.windows(ALICE_CTX)}
    assert set(stored) == {"rolling_5h", "balance"}
    assert stored["rolling_5h"].used_value == 95 and stored["rolling_5h"].status == "near"
    assert stored["rolling_5h"].details == {"extra_usage": False}
    assert stored["balance"].limit_value == Decimal("24.5")
    assert await usage.windows(BOB_CTX) == []


async def test_limits_are_versioned_and_private(stores: Stores) -> None:
    usage = stores.usage
    now = stores.clock.now()
    draft = LimitDraft(
        UUID(int=2630), "Daily", {"bot": str(BOT)}, "day", Decimal(5), "usd", "pause"
    )
    created = await usage.create_limit(ALICE_CTX, draft, now)
    assert created.version == 1 and created.target == {"bot": str(BOT)}
    assert [limit.id for limit in await usage.limits(ALICE_CTX)] == [draft.id]
    assert await usage.limits(BOB_CTX) == []

    switch = replace(draft, label="Switch", action="switch", switch_profile="fast")
    updated = await usage.update_limit(ALICE_CTX, draft.id, switch, 1, now)
    assert (updated.version, updated.action, updated.switch_profile) == (2, "switch", "fast")
    with pytest.raises(LimitConflict) as conflict:
        await usage.update_limit(ALICE_CTX, draft.id, switch, 1, now)
    assert conflict.value.current == 2
    with pytest.raises(LimitNotFound):
        await usage.update_limit(BOB_CTX, draft.id, switch, 2, now)
    with pytest.raises(LimitNotFound):
        await usage.delete_limit(BOB_CTX, draft.id)
    await usage.delete_limit(ALICE_CTX, draft.id)
    with pytest.raises(LimitNotFound):
        await usage.delete_limit(ALICE_CTX, draft.id)
    types = [event.type for event in await stores.events.list(ALICE_CTX)]
    assert types == ["usage.limit_created", "usage.limit_updated", "usage.limit_deleted"]


def test_invalid_records_and_limits_are_rejected() -> None:
    with pytest.raises(InvalidUsage):
        _call(input_tokens=-1)
    with pytest.raises(InvalidUsage):
        _call(currency=None)
    with pytest.raises(InvalidUsage):
        _call(ts=datetime(2026, 11, 2, 9))  # noqa: DTZ001
    base = LimitDraft(UUID(int=1), "x", {}, "day", Decimal(1), "usd", "warn")
    for changes in (
        {"amount": Decimal(0)},
        {"target": {"bot": "not-a-uuid"}},
        {"target": {"model": "a", "bot": str(BOT)}},
        {"target": {"workflow": "w"}},
        {"action": "switch"},
        {"switch_profile": "fast"},
    ):
        with pytest.raises(InvalidUsage):
            replace(base, **changes)  # type: ignore[arg-type]
