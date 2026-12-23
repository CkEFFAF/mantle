"""W-03: each owner sees a consistent, scoped projection of real automation history."""

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from psycopg.types.json import Jsonb
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db
from test_workspace_store import BOTS, ME, NOW, ONE, OTHER, THEM, THREE, TWO, defaults, uid
from test_workspace_store import workspace_db as workspace_db

from mantle.core.tenancy import TenantContext
from mantle.substrate.automation_overview import PostgresAutomationOverviewStore
from mantle.substrate.automation_overview_fakes import InMemoryAutomationOverviewStore
from mantle.substrate.automation_overview_protocol import (
    AutomationItem,
    AutomationOverviewStore,
    AutomationSnapshot,
)
from mantle.substrate.database import Database
from mantle.substrate.workspaces import PostgresWorkspaceStore
from mantle.substrate.workspaces_protocol import NotFound, WorkspaceBot

RESEARCH, LEARNING, DAILY = defaults()
DAILY = replace(DAILY, bots=(WorkspaceBot(TWO, True), WorkspaceBot(ONE, False, 1)))
LAB = RESEARCH.scope_id + "/project:lab"
HUB = DAILY.scope_id + "/project:hub"
LATER = NOW + timedelta(hours=2)
DUE = NOW + timedelta(hours=1)
ROUTINE = AutomationItem(uid(100), ONE, "routine", "schedule", "Daily", True, LATER, None, None, 0)
QUEUED = AutomationItem(uid(101), ONE, "trigger", "event", "Train", True, None, NOW, "failed", 2)
PAUSED = AutomationItem(uid(102), TWO, "trigger", "absence", "Away", False, None, NOW, "failed", 3)
UNASSIGNED = AutomationItem(
    uid(103), THREE, "trigger", "webhook", "Hook", True, None, None, None, 0
)
FOREIGN = AutomationItem(uid(104), OTHER, "trigger", "event", "Foreign", True, None, None, None, 0)
REMINDER = AutomationItem(
    uid(120), ONE, "reminder", "remind", "Bot 自提醒", True, LATER, None, None, 0
)
PAST = AutomationItem(
    uid(121), ONE, "reminder", "remind", "Bot 自提醒", False, None, DUE, "failed", 2
)
RULE = AutomationItem(
    uid(140), None, "research_rule", "event", "Check", False, None, NOW, "failed", 2
)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def overview(request: pytest.FixtureRequest) -> AutomationOverviewStore:
    if request.param == "postgres":
        return PostgresAutomationOverviewStore(request.getfixturevalue("overview_db"))
    store = InMemoryAutomationOverviewStore(bots=BOTS.copy())
    for user, spaces in ((OWNER, (RESEARCH, LEARNING, DAILY)), (STRANGER, defaults(STRANGER))):
        for space in spaces:
            store.spaces[user, space.id] = space.key
            for member in space.bots:
                store.memberships.add((user, space.id, member.bot_id))
                store.positions[user, space.id, member.bot_id] = member.idx
    for item in (
        ROUTINE,
        QUEUED,
        PAUSED,
        UNASSIGNED,
        FOREIGN,
        REMINDER,
        PAST,
        RULE,
        replace(PAST, id=uid(122), last_fired_at=NOW, failure_streak=1),
    ):
        if item.source == "reminder":
            item = replace(item, name="private")
        owner = STRANGER if item.bot_id == OTHER else OWNER
        store.items.append((owner, item))
        if item.source in ("reminder", "research_rule"):
            store.scopes[owner, item.id] = LAB
    return store


async def test_scoped_members_routines_and_project_history(
    overview: AutomationOverviewStore,
) -> None:
    research = await overview.overview(ME, "research")
    assert research == AutomationSnapshot(
        RESEARCH.id, "research", (ONE,), (REMINDER, PAST, RULE, QUEUED)
    )
    assert await overview.overview(ME, str(RESEARCH.id)) == research
    assert await overview.overview(ME, "daily") == AutomationSnapshot(
        DAILY.id, "daily", (TWO, ONE), (ROUTINE, QUEUED, PAUSED)
    )
    assert await overview.overview(ME, "learning") == AutomationSnapshot(
        LEARNING.id, "learning", (), ()
    )


async def test_global_includes_unassigned_bots_once_and_redacts(
    overview: AutomationOverviewStore,
) -> None:
    snapshot = await overview.overview(ME, None)
    assert snapshot == AutomationSnapshot(
        None, None, (ONE, TWO, THREE), (REMINDER, PAST, RULE, ROUTINE, QUEUED, PAUSED, UNASSIGNED)
    )
    assert "private" not in repr(snapshot)
    assert await overview.overview(THEM, None) == AutomationSnapshot(
        None, None, (OTHER,), (FOREIGN,)
    )
    assert await overview.overview(THEM, str(RESEARCH.id)) == AutomationSnapshot(
        RESEARCH.id, "research", (OTHER,), (FOREIGN,)
    )
    empty = TenantContext(uid(789))
    assert await overview.overview(empty, None) == AutomationSnapshot(None, None, (), ())
    with pytest.raises(NotFound):
        await overview.overview(empty, str(RESEARCH.id))
    with pytest.raises(NotFound):
        await overview.overview(ME, "unknown")


def _triggers(conn: psycopg.Connection[tuple[object, ...]]) -> None:
    conn.execute(
        """INSERT INTO public.conversations
           (id,owner_kind,owner_id,kind,scope_id,bot_ids,created_at,updated_at)
           VALUES (%s,'user',%s,'project',%s,%s,%s,%s)""",
        (uid(90), OWNER, HUB, [ONE, TWO], NOW, NOW),
    )
    for item, kind, deleted in (
        (ROUTINE, "schedule", False),
        (QUEUED, "event", False),
        (PAUSED, "absence", False),
        (UNASSIGNED, "webhook", False),
        (FOREIGN, "event", False),
        (replace(QUEUED, id=uid(105)), "manual", False),
        (replace(PAUSED, id=uid(106)), "event", True),
    ):
        template = {"description": "private"}
        if kind == "schedule":
            template["conversation_id"] = str(uid(90))
        conn.execute(
            """INSERT INTO public.triggers(
                id,owner_kind,owner_id,bot_id,name,kind,spec,task_template,enabled,next_fire_at,
                last_fired_at,last_result,failure_streak,created_at,armed_at,updated_at,
                deleted_at,webhook_secret_hash)
                VALUES(%s,'user',%s,%s,%s,%s,'{}',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                item.id,
                STRANGER if item == FOREIGN else OWNER,
                item.bot_id,
                item.name,
                kind,
                Jsonb(template),
                item.enabled,
                item.next_fire_at if item.enabled else LATER,
                item.last_fired_at,
                "queued" if item == QUEUED else item.last_result,
                1 if item == QUEUED else item.failure_streak,
                NOW,
                NOW,
                NOW,
                NOW if deleted else None,
                bytes(32) if kind == "webhook" else None,
            ),
        )
    conn.execute(
        """INSERT INTO public.tasks(
            id,owner_kind,owner_id,bot_id,title,status,created_by,created_at,updated_at,trigger_id)
            VALUES (%s,'user',%s,%s,'private','failed','{}',%s,%s,%s)""",
        (uid(110), OWNER, ONE, NOW, NOW, QUEUED.id),
    )
    conn.execute(
        """INSERT INTO public.trigger_fires(
            owner_kind,owner_id,trigger_id,dedupe_key,fired_at,task_id,outcome,generation)
            VALUES ('user',%s,%s,'event',%s,%s,'queued',1)""",
        (OWNER, QUEUED.id, NOW, uid(110)),
    )


def _reminders(conn: psycopg.Connection[tuple[object, ...]]) -> None:
    conn.execute(
        """INSERT INTO public.runs(
            id,owner_kind,owner_id,task_id,bot_id,attempt,status,started_at,ended_at)
            VALUES (%s,'user',%s,%s,%s,1,'failed',%s,%s)""",
        (uid(111), OWNER, uid(110), ONE, NOW, NOW),
    )
    conn.execute(
        """INSERT INTO public.tasks(
            id,owner_kind,owner_id,bot_id,title,status,created_by,created_at,updated_at,
            kind,duty,subject,input)
            VALUES (%s,'user',%s,%s,'private','failed','{}',%s,%s,'duty','bot.remind',%s,'{}')""",
        (uid(112), OWNER, ONE, DUE, DUE, Jsonb({"project": LAB, "reminder_id": str(PAST.id)})),
    )
    for i, (status, version, due) in enumerate(
        (
            ("scheduled", 2, LATER),
            ("dispatched", 3, DUE),
            ("failed", 3, NOW),
            ("pending", 1, LATER),
            ("cancelled", 2, LATER),
        ),
        120,
    ):
        conn.execute(
            """INSERT INTO public.bot_reminders(
               owner_kind,owner_id,id,scope_id,bot_id,run_id,due_at,created_at,note,
               ref_count,fingerprint,status,version,task_id)
               VALUES ('user',%s,%s,%s,%s,%s,%s,%s,'private',0,%s,%s,%s,%s)""",
            (
                OWNER,
                uid(i),
                LAB,
                ONE,
                uid(111),
                due,
                NOW - timedelta(minutes=1),
                f"{i:064x}",
                status,
                version,
                uid(112) if status == "dispatched" else None,
            ),
        )


def _rules(conn: psycopg.Connection[tuple[object, ...]]) -> None:
    conn.execute(
        """INSERT INTO public.research_auto_rules(
            owner_kind,owner_id,id,scope_id,name,trigger,actions,enabled,created_at,updated_at)
            VALUES ('user',%s,%s,%s,'Check','{}','["private"]',false,%s,%s)""",
        (OWNER, RULE.id, LAB, NOW, NOW),
    )
    for i, outcome in enumerate(("failed", "done", "failed", "skipped_limit", "failed", "dry_run")):
        conn.execute(
            """INSERT INTO public.research_auto_firings(
               owner_kind,owner_id,id,rule_id,event_id,dedupe_key,outcome,created_at)
               VALUES ('user',%s,%s,%s,%s,%s,%s,%s)""",
            (
                OWNER,
                uid(150 + i),
                RULE.id,
                uid(160 + i),
                str(i),
                outcome,
                NOW + timedelta(minutes=i - 4),
            ),
        )


@pytest.fixture
async def overview_db(
    workspace_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    workspaces = PostgresWorkspaceStore(workspace_db)
    await workspaces.ensure(ME, (RESEARCH, LEARNING, DAILY), NOW)
    await workspaces.ensure(THEM, defaults(STRANGER), NOW)
    url = psycopg_url(migrated_database.admin)
    try:
        with psycopg.connect(url) as conn:
            for scope, parent in ((LAB, RESEARCH.scope_id), (HUB, DAILY.scope_id)):
                conn.execute(
                    """INSERT INTO public.scopes(id,owner_kind,owner_id,kind,parent_id)
                       VALUES (%s,'user',%s,'project',%s)""",
                    (scope, OWNER, parent),
                )
            _triggers(conn)
            _reminders(conn)
            _rules(conn)
        yield workspace_db
    finally:
        with psycopg.connect(url) as conn:
            conn.execute("DELETE FROM public.research_auto_rules WHERE owner_id=%s", (OWNER,))
            conn.execute("DELETE FROM public.runs WHERE owner_id=%s", (OWNER,))
            conn.execute("DELETE FROM public.conversations WHERE owner_id=%s", (OWNER,))


@pytest.mark.integration
async def test_stale_receipt_cannot_override_rearmed_trigger(
    overview_db: Database, migrated_database: DatabaseUrls
) -> None:
    store = PostgresAutomationOverviewStore(overview_db)
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute("UPDATE public.triggers SET version=2 WHERE id=%s", (QUEUED.id,))
    snapshot = await store.overview(ME, "research")
    assert replace(QUEUED, last_result="queued", failure_streak=1) in snapshot.items
