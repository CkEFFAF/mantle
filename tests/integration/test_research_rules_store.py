"""Rule edits, debounced revisions and bot reads under two tenants."""

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import group_db as group_db
from test_research_store import ME, NOW, SCOPE, THEM, uid

from mantle.substrate.database import Database
from mantle.substrate.research_rules import PostgresRuleStore
from mantle.substrate.research_rules_fakes import InMemoryRuleStore
from mantle.substrate.research_rules_protocol import (
    BotRead,
    InvalidRule,
    ResearchDoc,
    RuleConflict,
    RuleNotFound,
    RuleStore,
    StopRule,
)

ENTRY, BOT = uid(41), uid(42)


@pytest.fixture
async def docs_db(group_db: Database, migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    owner = ME.user_id
    try:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "INSERT INTO public.scopes (id,owner_kind,owner_id,kind) VALUES (%s,'user',%s,'user')",
                (f"user:{owner}", owner),
            )
            conn.execute(
                """INSERT INTO public.library_items
                 (owner_kind,owner_id,id,scope_id,name,kind,tags,trust,provenance,version,created_at,updated_at)
                 VALUES ('user',%s,%s,%s,'Notes','folder','{}','untrusted','{}',1,%s,%s)""",
                (owner, ENTRY, f"user:{owner}", NOW, NOW),
            )
            conn.execute(
                """INSERT INTO public.bots
               (id,owner_kind,owner_id,slug,name,avatar_color,role,scope_id,permission_mode,created_at,updated_at)
               VALUES (%s,'user',%s,'reader','Reader','#123456','assistant@1',%s,'{}',%s,%s)""",
                (BOT, owner, f"user:{owner}", NOW, NOW),
            )
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("DELETE FROM public.research_stop_rules WHERE owner_id=%s", (owner,))
            conn.execute("DELETE FROM public.library_items WHERE owner_id=%s", (owner,))
            conn.execute("DELETE FROM public.bots WHERE owner_id=%s", (owner,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def rules(request: pytest.FixtureRequest) -> RuleStore:
    if request.param == "postgres":
        return PostgresRuleStore(request.getfixturevalue("docs_db"))
    store = InMemoryRuleStore()
    store.entries.add((ME.user_id, ENTRY))
    store.bots.add((ME.user_id, BOT))
    return store


async def test_rule_conflicts_and_tenant_isolation(rules: RuleStore) -> None:
    rule = StopRule(uid(50), SCOPE, "R1", {"op": "no_improve", "metric": "loss", "patience": 3})
    with pytest.raises(InvalidRule):
        await rules.save_rule(ME, replace(rule, rule={**rule.rule, "patience": 0}), NOW)
    first = await rules.save_rule(ME, rule, NOW)
    assert await rules.rules(ME, SCOPE) == [first] and await rules.rules(THEM, SCOPE) == []
    assert await rules.get_rule(ME, first.id) == first
    with pytest.raises(RuleNotFound):
        await rules.get_rule(THEM, first.id)
    saved = await rules.save_rule(ME, replace(first, enabled=False), NOW, expected=1)
    assert await rules.get_rule(ME, first.id) == saved
    assert saved.version == 2 and not saved.enabled
    with pytest.raises(RuleConflict):
        await rules.save_rule(ME, rule, NOW, expected=1)
    with pytest.raises(RuleNotFound):
        await rules.delete_rule(THEM, rule.id)
    with pytest.raises(RuleConflict):
        await rules.delete_rule(ME, rule.id, expected=1)
    with pytest.raises(RuleNotFound):
        await rules.delete_rule(THEM, rule.id, expected=2)
    await rules.delete_rule(ME, rule.id, expected=2)
    with pytest.raises(RuleNotFound):
        await rules.get_rule(ME, first.id)
    assert await rules.rules(ME, SCOPE) == []


async def test_revision_debounce_and_bot_read_isolation(rules: RuleStore) -> None:
    doc = await rules.save_doc(ME, ResearchDoc(uid(51), SCOPE, ENTRY, "D-01", "domain"), NOW)
    assert await rules.get_doc(ME, doc.id) == doc
    assert await rules.docs(ME, SCOPE) == [doc]
    assert await rules.docs(THEM, SCOPE) == []
    with pytest.raises(RuleNotFound):
        await rules.get_doc(THEM, doc.id)
    with pytest.raises(RuleNotFound):
        await rules.save_doc(THEM, doc, NOW)
    read = BotRead(BOT, doc.id, 1, NOW)
    with pytest.raises(RuleNotFound):
        await rules.mark_read(THEM, read)
    assert await rules.mark_read(ME, read) == read
    assert await rules.reads(THEM, BOT) == []
    assert await rules.bump_revision(ME, ENTRY, NOW + timedelta(seconds=29)) == []
    later = NOW + timedelta(seconds=30)
    assert await rules.bump_revision(THEM, ENTRY, later) == []
    assert await rules.bump_revision(ME, ENTRY, later) == [
        replace(doc, revision=2, revised_at=later)
    ]
    assert await rules.reads(ME, BOT) == [read]
    newer = replace(read, revision_read=2, read_at=later)
    assert await rules.mark_read(ME, newer) == newer
    assert await rules.mark_read(ME, read) == newer
    assert await rules.reads(ME, BOT) == [newer]


async def test_onboarding_lists_only_flagged_docs_of_the_owner(rules: RuleStore) -> None:
    # The fixture entry is a folder: no readable text, so readers fall back to the summary.
    if isinstance(rules, InMemoryRuleStore):
        rules.texts[ME.user_id, ENTRY] = ("Notes", None, "untrusted")
    plain = await rules.save_doc(ME, ResearchDoc(uid(60), SCOPE, ENTRY, "D-01", "domain"), NOW)
    second = ResearchDoc(uid(61), SCOPE, ENTRY, "M-02", "manual", True, 5, summary="3 seeds")
    first = ResearchDoc(uid(62), SCOPE, ENTRY, "M-01", "manual", True, 1, summary="naming")
    for doc in (second, first):
        await rules.save_doc(ME, doc, NOW)
    items = await rules.onboarding(ME, SCOPE)
    assert [i.doc.code for i in items] == ["M-01", "M-02"]
    assert plain.id not in {i.doc.id for i in items}
    assert all(i.title == "Notes" and i.text is None for i in items)
    assert items[1].doc.summary == "3 seeds"
    assert await rules.onboarding(THEM, SCOPE) == []
    assert await rules.onboarding(ME, SCOPE + "-other") == []
