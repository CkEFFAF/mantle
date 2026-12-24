"""Run the usage store contract against the fake and PostgreSQL stores."""

import asyncio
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
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import EventLog
from mantle.substrate.providers import PostgresInstanceProviderStore, PostgresProviderStore
from mantle.substrate.providers_protocol import (
    AccountChanges,
    AccountDraft,
    CatalogModel,
    SealedSecret,
)
from mantle.substrate.usage import PostgresUsageStore
from mantle.substrate.usage_fakes import InMemoryUsageStore
from mantle.substrate.usage_protocol import (
    HOSTED_DAILY_MICROUSD,
    HostedPreference,
    HostedPreferenceConflict,
    HostedQuote,
    HostedTarget,
    HostedTargetUnavailable,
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
HOSTED_MODEL = "spend-fixture-2026-11-02"
OTHER_MODEL = "spend-other-fixture-2026-11-02"
HOSTED_RATES: JsonObject = {"context_tokens": 4096, "input_usd": "1", "output_usd": "2"}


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
            for table in (
                "hosted_model_reservations",
                "hosted_model_preferences",
                "provider_accounts",
                "usage_records",
                "usage_hourly",
                "quota_windows",
                "usage_limits",
            ):
                conn.execute(
                    f"DELETE FROM public.{table} WHERE owner_id = ANY(%s::uuid[])",  # noqa: S608
                    (owners,),
                )
            conn.execute("DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute(
                "DELETE FROM admin.models WHERE adapter = 'openai' AND model = ANY(%s::text[])",
                ([HOSTED_MODEL, OTHER_MODEL],),
            )


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> Stores:
    clock = FakeClock(SystemClock().now())
    if request.param == "postgres":
        db = request.getfixturevalue("usage_db")
        events = PostgresEventLog(db, clock)
        return Stores(PostgresUsageStore(db, events), events, clock)
    memory = InMemoryEventLog(clock)
    return Stores(InMemoryUsageStore(memory), memory, clock)


@pytest.fixture
async def hosted_usage(stores: Stores, request: pytest.FixtureRequest) -> UsageStore:
    if isinstance(stores.usage, PostgresUsageStore):
        db = request.getfixturevalue("usage_db")
        await _certify_models(db)
        for tenant, account in ((ALICE_CTX, ACCOUNT), (BOB_CTX, OTHER_ACCOUNT)):
            await _add_provider(db, tenant, account)
    return stores.usage


async def _certify_models(db: Database) -> None:
    catalog = PostgresInstanceProviderStore(db)
    for model in (HOSTED_MODEL, OTHER_MODEL):
        await catalog.upsert_model(
            CatalogModel("openai", model, {"json": True, "hosted_fallback": HOSTED_RATES}, [], HOUR)
        )


async def _add_provider(db: Database, ctx: TenantContext, account: UUID) -> PostgresProviderStore:
    providers = PostgresProviderStore(db, PostgresEventLog(db, SystemClock()))
    await providers.create(
        ctx,
        AccountDraft(account, "openai", "Test", None, SealedSecret(b"fixture", "test"), "…"),
        HOUR,
    )
    return providers


def _quote(maximum: int, account_version: int = 1) -> HostedQuote:
    return HostedQuote(maximum, account_version, HOSTED_RATES)


async def test_hosted_reservations_serialize_per_tenant_and_utc_day(
    hosted_usage: UsageStore,
) -> None:
    alice = await hosted_usage.set_hosted_preference(
        ALICE_CTX, HostedTarget(ACCOUNT, HOSTED_MODEL), 0, HOUR
    )
    bob = await hosted_usage.set_hosted_preference(
        BOB_CTX, HostedTarget(OTHER_ACCOUNT, HOSTED_MODEL), 0, HOUR
    )
    day = HOUR.date()
    clock = FakeClock(HOUR)
    held = await asyncio.gather(
        *(
            hosted_usage.reserve_hosted(ALICE_CTX, alice, UUID(int=i), _quote(250_000), clock)
            for i in range(1, 7)
        )
    )
    assert sum(entry is not None for entry in held) == 2
    assert await hosted_usage.hosted_spent(ALICE_CTX, day) == HOSTED_DAILY_MICROUSD
    assert await hosted_usage.hosted_spent(BOB_CTX, day) == 0
    assert not await hosted_usage.reserve_hosted(BOB_CTX, alice, UUID(int=7), _quote(1), clock)
    assert await hosted_usage.reserve_hosted(BOB_CTX, bob, UUID(int=1), _quote(240_000), clock)
    tomorrow = day + timedelta(days=1)
    clock.advance(timedelta(days=1))
    assert await hosted_usage.reserve_hosted(ALICE_CTX, alice, UUID(int=8), _quote(500_000), clock)
    assert await hosted_usage.hosted_spent(ALICE_CTX, tomorrow) == HOSTED_DAILY_MICROUSD


async def test_hosted_consent_revocation_keeps_holds_and_settlement_is_fenced(
    hosted_usage: UsageStore,
) -> None:
    day, first, next_call = HOUR.date(), UUID(int=1), UUID(int=2)
    clock = FakeClock(HOUR)
    assert await hosted_usage.hosted_preference(ALICE_CTX) == HostedPreference()
    assert not await hosted_usage.reserve_hosted(
        ALICE_CTX, HostedPreference(), first, _quote(1), clock
    )
    target = HostedTarget(ACCOUNT, HOSTED_MODEL)
    enabled = await hosted_usage.set_hosted_preference(ALICE_CTX, target, 0, HOUR)
    assert await hosted_usage.reserve_hosted(ALICE_CTX, enabled, first, _quote(400_000), clock)
    assert not await hosted_usage.reserve_hosted(ALICE_CTX, enabled, first, _quote(1), clock)
    disabled = await hosted_usage.set_hosted_preference(ALICE_CTX, None, enabled.version, HOUR)
    assert not await hosted_usage.reserve_hosted(ALICE_CTX, enabled, next_call, _quote(1), clock)
    with pytest.raises(HostedPreferenceConflict) as stale:
        await hosted_usage.set_hosted_preference(ALICE_CTX, target, enabled.version, HOUR)
    assert stale.value.current == disabled.version
    changed = await hosted_usage.set_hosted_preference(
        ALICE_CTX, HostedTarget(ACCOUNT, OTHER_MODEL), disabled.version, HOUR
    )
    assert not await hosted_usage.reserve_hosted(
        ALICE_CTX, changed, next_call, _quote(100_001), clock
    )
    assert not await hosted_usage.settle_hosted(BOB_CTX, first, 0)
    assert not await hosted_usage.settle_hosted(ALICE_CTX, first, 400_001)
    assert await hosted_usage.settle_hosted(ALICE_CTX, first, 120_000)
    assert not await hosted_usage.settle_hosted(ALICE_CTX, first, 0)
    assert await hosted_usage.reserve_hosted(ALICE_CTX, changed, next_call, _quote(380_000), clock)
    assert await hosted_usage.hosted_spent(ALICE_CTX, day) == HOSTED_DAILY_MICROUSD


@pytest.mark.integration
async def test_hosted_preference_foreign_key_is_tenant_scoped(usage_db: Database) -> None:
    clock = SystemClock()
    events = PostgresEventLog(usage_db, clock)
    provider = PostgresProviderStore(usage_db, events)
    usage = PostgresUsageStore(usage_db, events)
    await provider.create(
        ALICE_CTX,
        AccountDraft(ACCOUNT, "openai", "Test", None, SealedSecret(b"fixture", "test"), "…"),
        HOUR,
    )
    with pytest.raises(HostedTargetUnavailable):
        await usage.set_hosted_preference(BOB_CTX, HostedTarget(ACCOUNT, "text"), 0, HOUR)
    target = HostedTarget(ACCOUNT, "text")
    enabled = await usage.set_hosted_preference(ALICE_CTX, target, 0, HOUR)
    assert await usage.hosted_preference(BOB_CTX) == HostedPreference()
    await provider.delete(ALICE_CTX, ACCOUNT)
    assert await usage.hosted_preference(ALICE_CTX) == HostedPreference(None, enabled.version + 1)
    with pytest.raises(HostedPreferenceConflict):
        await usage.set_hosted_preference(ALICE_CTX, None, enabled.version, HOUR)
    with pytest.raises(HostedPreferenceConflict):
        await usage.set_hosted_preference(ALICE_CTX, None, 0, HOUR)


@pytest.mark.integration
async def test_hosted_budget_samples_the_day_after_the_tenant_row_lock(usage_db: Database) -> None:
    clock = FakeClock(HOUR.replace(hour=23, minute=59))
    events = PostgresEventLog(usage_db, SystemClock())
    usage = PostgresUsageStore(usage_db, events)
    await _certify_models(usage_db)
    await _add_provider(usage_db, ALICE_CTX, ACCOUNT)
    preference = await usage.set_hosted_preference(
        ALICE_CTX, HostedTarget(ACCOUNT, HOSTED_MODEL), 0, clock.now()
    )
    assert await usage.reserve_hosted(ALICE_CTX, preference, UUID(int=401), _quote(500_000), clock)
    async with usage_db.tenant_transaction(ALICE_CTX) as conn:
        await conn.fetchval("SELECT version FROM public.hosted_model_preferences FOR UPDATE")
        pending = asyncio.create_task(
            usage.reserve_hosted(ALICE_CTX, preference, UUID(int=402), _quote(500_000), clock)
        )
        async with asyncio.timeout(2):
            while usage_db.pool_sizes() != (2, 0):
                await asyncio.sleep(0.005)
        clock.advance(timedelta(minutes=1))
    assert await pending == clock.now()
    assert await usage.hosted_spent(ALICE_CTX, HOUR.date()) == 500_000
    assert await usage.hosted_spent(ALICE_CTX, clock.now().date()) == 500_000


@pytest.mark.integration
async def test_hosted_reservation_rechecks_model_and_account_snapshot(usage_db: Database) -> None:
    clock = FakeClock(HOUR)
    usage = PostgresUsageStore(usage_db, PostgresEventLog(usage_db, SystemClock()))
    await _certify_models(usage_db)
    providers = await _add_provider(usage_db, ALICE_CTX, ACCOUNT)
    preference = await usage.set_hosted_preference(
        ALICE_CTX, HostedTarget(ACCOUNT, HOSTED_MODEL), 0, HOUR
    )
    attempt = UUID(int=505)
    await providers.set_enabled(ALICE_CTX, ACCOUNT, HOSTED_MODEL, False, HOUR)
    assert not await usage.reserve_hosted(ALICE_CTX, preference, attempt, _quote(1), clock)
    await providers.set_enabled(ALICE_CTX, ACCOUNT, HOSTED_MODEL, True, HOUR)
    account = await providers.update(ALICE_CTX, ACCOUNT, AccountChanges(label="Changed"), 1, HOUR)
    assert not await usage.reserve_hosted(ALICE_CTX, preference, attempt, _quote(1), clock)
    catalog = PostgresInstanceProviderStore(usage_db)
    await catalog.upsert_model(CatalogModel("openai", HOSTED_MODEL, {"json": True}, [], HOUR))
    assert not await usage.reserve_hosted(
        ALICE_CTX, preference, attempt, _quote(1, account.version), clock
    )
    assert await usage.hosted_spent(ALICE_CTX, HOUR.date()) == 0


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


async def test_prompt_calibration_is_private_and_uses_closed_period(stores: Stores) -> None:
    usage = stores.usage
    window = HOUR, HOUR + timedelta(weeks=1)
    for sample in range(12):
        await usage.record(
            ALICE_CTX, _call(prompt_adapter="openai", prompt_bytes=150 + sample * 10)
        )
        await usage.record(BOB_CTX, _call(prompt_adapter="openai", prompt_bytes=500))
        await usage.record(ALICE_CTX, _call(ts=window[1], prompt_adapter="openai", prompt_bytes=90))
    await usage.record(ALICE_CTX, _call(-1, prompt_adapter="openai", prompt_bytes=90))
    await usage.record(ALICE_CTX, _call(prompt_adapter="deepseek", prompt_bytes=100))
    await usage.record(ALICE_CTX, _call(outcome="error"))

    assert await usage.prompt_calibration(ALICE_CTX, *window) == {"openai": 1.7}
    assert await usage.prompt_calibration(BOB_CTX, *window) == {"openai": 5.0}
    with pytest.raises(InvalidUsage, match="prompt size"):
        _call(outcome="error", prompt_adapter="openai", prompt_bytes=120)


async def test_daily_projection_groups_hours_and_preserves_unpriced_calls(stores: Stores) -> None:
    usage = stores.usage
    start = HOUR.replace(hour=0)
    end = start + timedelta(days=2)
    await usage.record(ALICE_CTX, _call(ts=start - timedelta(seconds=1)))
    await usage.record(ALICE_CTX, _call(ts=end))
    await usage.record(ALICE_CTX, _call(ts=start))
    await usage.record(ALICE_CTX, _call())
    await usage.record(ALICE_CTX, _call(cost=Decimal("3"), currency="cny"))
    await usage.record(ALICE_CTX, _call(cost=None, currency=None))
    await usage.record(ALICE_CTX, _call(ts=start + timedelta(days=1), bot_id=None))
    await usage.record(BOB_CTX, _call())
    rows = await usage.daily_usage(ALICE_CTX, start, end)
    assert len(rows) == 4
    assert {(r.day, r.currency, r.requests, r.tokens, r.cost, r.bot_id) for r in rows} == {
        (start.date(), "usd", 2, 240, Decimal("0.02"), BOT),
        (start.date(), "cny", 1, 120, Decimal("3"), BOT),
        (start.date(), None, 1, 120, None, BOT),
        ((start + timedelta(days=1)).date(), "usd", 1, 120, Decimal("0.01"), None),
    }
    assert all(r.scope_id == f"user:{ALICE}/notes" and r.model == "sim-chat" for r in rows)
    assert sum(r.requests for r in await usage.daily_usage(BOB_CTX, start, end)) == 1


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


async def test_what_some_tasks_used_is_read_together(stores: Stores) -> None:
    usage, mine, other = stores.usage, UUID(int=9101), UUID(int=9102)
    await usage.record(ALICE_CTX, _call(task_id=mine))
    await usage.record(ALICE_CTX, _call(5, task_id=mine, cost=Decimal("2"), currency="cny"))
    await usage.record(ALICE_CTX, _call(6, task_id=mine, cost=None, currency=None))
    await usage.record(ALICE_CTX, _call(7, task_id=other, outcome="error"))
    await usage.record(ALICE_CTX, _call(8))
    await usage.record(BOB_CTX, _call(task_id=mine))
    found = await usage.of_tasks(ALICE_CTX, [mine, other, UUID(int=9103)], HOUR)
    assert set(found) == {mine, other}
    assert (found[mine].requests, found[mine].input_tokens, found[mine].errors) == (3, 300, 0)
    assert found[mine].cost == {"usd": Decimal("0.01"), "cny": Decimal("2")}
    assert found[other].errors == 1
    later = await usage.of_tasks(ALICE_CTX, [mine], HOUR + timedelta(minutes=5))
    assert later[mine].requests == 2
    assert (await usage.of_tasks(BOB_CTX, [mine, other], HOUR))[mine].requests == 1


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
