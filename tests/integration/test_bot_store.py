"""Run the role template and bot contracts against the fake and PostgreSQL stores."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots import PostgresBotStore, PostgresTemplateStore
from mantle.substrate.bots_fakes import InMemoryBotStore, InMemoryTemplateStore
from mantle.substrate.bots_protocol import (
    BotChanges,
    BotConflict,
    BotDraft,
    BotNotFound,
    BotStore,
    TemplateNotFound,
    TemplateStore,
    with_style,
)
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.events_protocol import EventLog

ALICE = TenantContext(UUID(int=3001))
BOB = TenantContext(UUID(int=3002))
FIRST_TEMPLATES = {"coding", "general", "lab", "library", "ops", "research", "schedule", "writing"}


@dataclass(slots=True)
class Stores:
    bots: BotStore
    templates: TemplateStore
    events: EventLog
    clock: FakeClock
    postgres: bool


@pytest.fixture
async def bot_db(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    db = await Database.open(migrated_database.app, min_size=1, max_size=2)
    try:
        yield db
    finally:
        await db.close()
        owners = [ALICE.user_id, BOB.user_id]
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("DELETE FROM public.bots WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])", (owners,))
            conn.execute("DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])", (owners,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(request: pytest.FixtureRequest) -> Stores:
    clock = FakeClock(SystemClock().now())
    if request.param == "postgres":
        db = request.getfixturevalue("bot_db")
        events = PostgresEventLog(db, clock)
        return Stores(PostgresBotStore(db, events), PostgresTemplateStore(db), events, clock, True)
    memory = InMemoryEventLog(clock)
    return Stores(InMemoryBotStore(memory), InMemoryTemplateStore(), memory, clock, False)


async def test_templates_are_read_by_id_and_version(stores: Stores) -> None:
    templates = await stores.templates.templates()
    if stores.postgres:
        assert {t.id for t in templates} == FIRST_TEMPLATES
    general = await stores.templates.template("general")
    assert general.role == "general@1" and general.default_permission_mode["preset"]
    assert await stores.templates.template("general", 1) == general
    with pytest.raises(TemplateNotFound):
        await stores.templates.template("general", 99)
    with pytest.raises(TemplateNotFound):
        await stores.templates.template("missing")


async def test_bots_get_a_private_scope_and_stay_with_their_owner(stores: Stores) -> None:
    now = stores.clock.now()
    template = await stores.templates.template("general")
    draft = BotDraft(UUID(int=3010), "helper", "Helper", "#4f46e5", template)
    bot = await stores.bots.create(ALICE, draft, now)
    assert bot.scope_id == f"user:{ALICE.user_id}/agent:helper"
    assert (bot.role, bot.status, bot.version, bot.max_concurrent_runs) == (
        "general@1",
        "active",
        1,
        3,
    )
    assert bot.permission_mode == template.default_permission_mode
    assert bot.tools == template.tools and bot.sidebar == template.sidebar
    with pytest.raises(BotConflict) as taken:
        await stores.bots.create(ALICE, replace(draft, id=UUID(int=3011)), now)
    assert taken.value.reason == "slug"
    other = await stores.bots.create(BOB, replace(draft, id=UUID(int=3012)), now)
    assert other.scope_id == f"user:{BOB.user_id}/agent:helper"

    assert [b.id for b in await stores.bots.list_bots(ALICE)] == [draft.id]
    assert await stores.bots.get(BOB, draft.id) is None
    with pytest.raises(BotNotFound):
        await stores.bots.update(BOB, draft.id, BotChanges(name="Mine"), 1, now)


async def test_updates_are_versioned_and_pausing_is_an_event(stores: Stores) -> None:
    now = stores.clock.now()
    template = await stores.templates.template("general")
    draft = BotDraft(
        UUID(int=3020),
        "writer",
        "Writer",
        "#059669",
        template,
        projects=(),
        model_profiles={"chat": [{"account_id": str(UUID(int=1)), "model": "m"}]},
    )
    await stores.bots.create(ALICE, draft, now)
    renamed = await stores.bots.update(
        ALICE,
        draft.id,
        BotChanges(name="Editor", max_concurrent_runs=5, style="Short answers"),
        1,
        now,
    )
    assert (renamed.name, renamed.max_concurrent_runs, renamed.version) == ("Editor", 5, 2)
    assert renamed.model_profiles == draft.model_profiles
    assert renamed.style == "Short answers"
    assert with_style(renamed, "Be useful.").endswith("How to talk to the user: Short answers")
    with pytest.raises(BotConflict) as stale:
        await stores.bots.update(ALICE, draft.id, BotChanges(name="Old"), 1, now)
    assert stale.value.current == 2
    paused = await stores.bots.update(ALICE, draft.id, BotChanges(status="paused"), None, now)
    assert (paused.status, paused.version) == ("paused", 3)
    resumed = await stores.bots.update(ALICE, draft.id, BotChanges(status="active"), None, now)
    assert resumed.status == "active"
    types = [
        event.type
        for event in await stores.events.list(
            ALICE, types={"bot.created", "bot.updated", "bot.paused", "bot.resumed"}
        )
    ]
    assert types == ["bot.created", "bot.updated", "bot.paused", "bot.resumed"]


async def test_full_trust_keeps_rules_and_the_version(stores: Stores) -> None:
    now = stores.clock.now()
    template = await stores.templates.template("general")
    made = await stores.bots.create(
        ALICE, BotDraft(UUID(int=3030), "agent", "Agent", "#059669", template), now
    )
    rules = [{"class": "spend", "decision": "ask"}]
    mode = {"preset": "custom", "rules": rules}
    made = await stores.bots.update(ALICE, made.id, BotChanges(permission_mode=mode), None, now)
    with pytest.raises(BotNotFound):
        await stores.bots.set_full_trust(BOB, made.id, True, now)
    for _ in range(2):
        trusted = await stores.bots.set_full_trust(ALICE, made.id, True, now)
        assert trusted.permission_mode == {"preset": "full_trust", "rules": rules}
        assert trusted.version == made.version  # A running task goes on.
    back = await stores.bots.set_full_trust(ALICE, made.id, False, now)
    assert back.permission_mode == {"preset": "ask_for_risky", "rules": rules}
    changes = await stores.events.list(ALICE, types={"bot.updated"})
    assert len(changes) == 3
    # "Always allow" on a request for administrator rights writes the same rule as Settings.
    laptop, other = UUID(int=3031), UUID(int=3032)
    right = {"class": "device.admin", "device": str(laptop), "decision": "allow"}
    with pytest.raises(BotNotFound):
        await stores.bots.allow_admin(BOB, made.id, laptop, now)
    asks = [{**right, "decision": "ask"}, {**right, "device": str(other), "decision": "deny"}]
    changed = BotChanges(permission_mode={"preset": "full_trust", "rules": [*rules, *asks]})
    made = await stores.bots.update(ALICE, made.id, changed, None, now)
    for _ in range(2):
        given = await stores.bots.allow_admin(ALICE, made.id, laptop, now)
        assert given.permission_mode == {"preset": "full_trust", "rules": [*rules, asks[1], right]}
        assert given.version == made.version
