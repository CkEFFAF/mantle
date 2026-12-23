"""Exercise W-07 with actual group membership and the PostgreSQL application role."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from datetime import timedelta
from itertools import count

import asyncpg
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from conftest import ROOT as REPO_ROOT
from conftest import DatabaseUrls, psycopg_url
from isolated_postgres import isolated_database
from test_group_store import EDITOR, OWNER, STRANGER, VIEWER
from test_group_store import group_db as group_db
from test_workspace_store import NOW, ONE, OTHER, defaults, uid
from test_workspace_store import workspace_db as workspace_db

from mantle.auth.principal import background_principal
from mantle.context.protocol import CompileRequest, KnowledgeBoundary
from mantle.context.service import ContextCompiler, TokenEstimator
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.gateway.context_recall import ContextRecall
from mantle.gateway.shared_memory_read import SharedMemoryReads
from mantle.runtime.tools import ToolContext
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.context_source import PostgresContextSource
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.groups import PostgresGroupStore
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_protocol import (
    MemoryChanges,
    MemoryConflict,
    MemoryDraft,
    MemoryForbidden,
    MemoryNotFound,
    RecallQuery,
)
from mantle.substrate.memory_spaces import PostgresMemorySpaceStore
from mantle.substrate.memory_spaces_protocol import SpaceRules, Submission
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import TaskDraft
from mantle.substrate.workspaces import PostgresWorkspaceStore

GROUP, SOURCE, SENSITIVE = map(uid, range(870, 873))
ROOT = f"user:{OWNER}"


@dataclass(slots=True)
class Shared:
    db: Database
    groups: PostgresGroupStore
    memory: PostgresMemoryStore
    store: PostgresMemorySpaceStore
    admin: str

    owner: TenantContext = TenantContext(OWNER, (GROUP,), (GROUP,))
    editor: TenantContext = TenantContext(EDITOR, (GROUP,), (GROUP,))
    viewer: TenantContext = TenantContext(VIEWER, (GROUP,))
    stranger: TenantContext = TenantContext(STRANGER)


@pytest.fixture
async def shared(workspace_db: Database, migrated_database: DatabaseUrls) -> AsyncIterator[Shared]:
    clock = FakeClock(NOW)
    events = PostgresEventLog(workspace_db, clock)
    groups = PostgresGroupStore(workspace_db, events)
    memory = PostgresMemoryStore(workspace_db, events)
    keys = count(874)
    store = PostgresMemorySpaceStore(workspace_db, clock, lambda: uid(next(keys)))
    admin = psycopg_url(migrated_database.admin)
    result = Shared(workspace_db, groups, memory, store, admin)
    await groups.create(TenantContext(OWNER), GROUP, "Lab", NOW)
    try:
        await groups.set_member(result.owner, GROUP, "g18_editor", "editor", NOW)
        await groups.set_member(result.owner, GROUP, "g18_viewer", "viewer", NOW)
        await memory.remember(
            result.owner,
            MemoryDraft(
                SOURCE,
                ROOT,
                "fact",
                "Mica observation",
                summary="Private context",
                provenance={"kind": "system", "ref": "private-message"},
                tier="observed",
            ),
            NOW,
        )
        await memory.remember(
            result.owner,
            MemoryDraft(SENSITIVE, ROOT, "fact", "Skip this example", sensitivity="sensitive"),
            NOW,
        )
        yield result
    finally:
        with psycopg.connect(admin) as conn:
            conn.execute("DELETE FROM public.memory_proposal_sources WHERE group_id=%s", (GROUP,))
            conn.execute("DELETE FROM public.memory_proposals WHERE owner_id=%s", (GROUP,))
            conn.execute("DELETE FROM public.memory_items WHERE owner_id=%s", (GROUP,))
            conn.execute(
                "DELETE FROM public.memory_items WHERE id=ANY(%s::uuid[])", ([SOURCE, SENSITIVE],)
            )


def draft(rules_version: int = 0) -> Submission:
    return Submission(
        GROUP, "A publishable lab observation", "fact", "normal", "observed", rules_version
    )


@pytest.mark.integration
async def test_rules_and_proposal_access_use_actual_current_group_roles(shared: Shared) -> None:
    store = shared.store
    assert await store.spaces(shared.stranger, NOW) == []
    assert await store.rules(shared.viewer, GROUP) == SpaceRules()
    for ctx in (shared.editor, shared.viewer):
        with pytest.raises(MemoryForbidden):
            await store.put_rules(ctx, GROUP, SpaceRules(), NOW)
    with pytest.raises(MemoryForbidden):
        await store.submit(shared.viewer, draft(), NOW)
    forged = TenantContext(STRANGER, (GROUP,), (GROUP,))
    with pytest.raises(MemoryNotFound):
        await store.submit(forged, draft(), NOW)

    proposal = await store.submit(shared.editor, draft(), NOW)
    assert proposal.state == "pending"
    assert (await store.spaces(shared.viewer, NOW))[0].pending_count == 0
    assert (await store.spaces(shared.editor, NOW))[0].pending_count == 1
    assert (await store.spaces(shared.owner, NOW))[0].pending_count == 1
    assert await store.proposals(shared.viewer, GROUP, None, NOW) == []
    assert await store.proposals(shared.owner, GROUP, "pending", NOW) == [proposal]
    with pytest.raises(MemoryNotFound):
        await store.decide(shared.viewer, proposal.id, "approve", None, NOW)
    with pytest.raises(MemoryForbidden):
        await store.decide(shared.editor, proposal.id, "approve", None, NOW)

    outcomes = await asyncio.gather(
        store.put_rules(shared.owner, GROUP, SpaceRules(submit="direct"), NOW),
        store.put_rules(shared.owner, GROUP, SpaceRules(submit="self_confirm"), NOW),
        return_exceptions=True,
    )
    assert sum(isinstance(item, MemoryConflict) for item in outcomes) == 1
    rules = await store.rules(shared.owner, GROUP)
    assert rules.version == 1
    with pytest.raises(MemoryConflict):
        await store.decide(shared.owner, proposal.id, "approve", None, NOW)
    assert (
        await store.decide(shared.owner, proposal.id, "reject", "Closed", NOW)
    ).state == "rejected"

    await shared.groups.set_member(shared.owner, GROUP, "g18_editor", "viewer", NOW)
    with pytest.raises(MemoryForbidden):
        await store.submit(shared.editor, draft(rules.version), NOW)
    await shared.groups.remove_member(shared.owner, GROUP, EDITOR, NOW)
    with pytest.raises(MemoryNotFound):
        await store.rules(shared.editor, GROUP)
    assert await store.spaces(shared.editor, NOW) == []


@pytest.mark.integration
async def test_source_versions_privacy_and_group_copy_survives_leaving(shared: Shared) -> None:
    store = shared.store
    await shared.groups.set_member(shared.owner, GROUP, "g18_editor", "owner", NOW)
    request = replace(draft(), source_memory_id=SOURCE, source_version=1)
    pending = await store.submit(shared.owner, request, NOW)
    assert pending.source_memory_id == SOURCE
    other_view = await store.proposals(shared.editor, GROUP, None, NOW)
    assert [row.source_memory_id for row in other_view] == [None]
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with shared.db.tenant_transaction(shared.editor) as conn:
            await conn.fetchval(
                "SELECT source_memory_id FROM public.memory_proposal_sources WHERE proposal_id=$1",
                pending.id,
            )
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with shared.db.tenant_transaction(shared.editor) as conn:
            await conn.execute(
                """INSERT INTO public.memory_proposal_sources
                    (owner_id,group_id,proposal_id,source_memory_id,source_version)
                VALUES ($1,$2,$3,$4,1)""",
                EDITOR,
                GROUP,
                pending.id,
                SOURCE,
            )
    with pytest.raises(MemoryNotFound):
        await store.submit(shared.editor, request, NOW)
    with pytest.raises(MemoryForbidden):
        await store.submit(shared.owner, replace(request, source_memory_id=SENSITIVE), NOW)

    await shared.memory.update(shared.owner, SOURCE, MemoryChanges(content="Updated mica"), 1, NOW)
    with pytest.raises(MemoryConflict) as changed:
        await store.decide(shared.editor, pending.id, "approve", None, NOW)
    assert changed.value.current == 0
    live = await store.submit(shared.owner, replace(request, source_version=2), NOW)
    approval = await store.decide(shared.editor, live.id, "approve", None, NOW)
    assert approval.source_memory_id is None
    assert approval.result_memory_id is not None
    memory_id = approval.result_memory_id

    def stored() -> tuple[object, ...]:
        with psycopg.connect(shared.admin) as conn:
            row = conn.execute(
                "SELECT content,summary,provenance,tier,trust,shared_from FROM public.memory_items "
                "WHERE id=%s AND owner_id=%s",
                (memory_id, GROUP),
            ).fetchone()
        assert row is not None
        return row

    content, summary, provenance, tier, trust, origin = stored()
    assert content == request.text
    assert summary is None and provenance == {"kind": "system", "ref": f"memory:{memory_id}"}
    assert tier == "observed" and trust == "internal"
    assert origin == {"memory_id": str(SOURCE), "user_id": str(OWNER), "redacted": True}
    await shared.groups.remove_member(shared.editor, GROUP, OWNER, NOW)
    assert stored()[-1] == {"memory_id": str(SOURCE), "user_id": None, "redacted": True}
    with psycopg.connect(shared.admin) as audit:
        assert audit.execute(
            "SELECT count(*) FROM public.memory_proposal_sources WHERE owner_id=%s AND group_id=%s",
            (OWNER, GROUP),
        ).fetchone() == (0,)
    assert [row.id for row in await store.proposals(shared.editor, GROUP, "withdrawn", NOW)] == [
        pending.id
    ]
    with pytest.raises(MemoryNotFound):
        await store.proposals(shared.owner, GROUP, None, NOW)


@pytest.mark.integration
async def test_bot_confirm_expiration_and_concurrent_approval(shared: Shared) -> None:
    store = shared.store
    await store.put_rules(shared.owner, GROUP, SpaceRules(submit="direct"), NOW)
    with pytest.raises(MemoryNotFound):
        await store.submit(shared.owner, replace(draft(1), bot_id=OTHER), NOW)
    bot = await store.submit(shared.owner, replace(draft(1), bot_id=ONE), NOW)
    assert bot.approval == "self_confirm" and bot.state == "pending"
    await shared.groups.set_member(shared.owner, GROUP, "g18_editor", "owner", NOW)
    with pytest.raises(MemoryForbidden):
        await store.decide(shared.editor, bot.id, "approve", None, NOW)
    outcomes = await asyncio.gather(
        store.decide(shared.owner, bot.id, "approve", None, NOW),
        store.decide(shared.owner, bot.id, "approve", None, NOW),
        return_exceptions=True,
    )
    assert sum(isinstance(outcome, MemoryConflict) for outcome in outcomes) == 1
    (copied,) = await store.proposals(shared.owner, GROUP, "approved", NOW)
    assert copied.id == bot.id and copied.result_memory_id is not None

    decision = await store.submit(shared.editor, replace(draft(1), kind="decision"), NOW)
    assert decision.approval == "admin_approval"
    assert await store.proposals(shared.owner, GROUP, "expired", NOW + timedelta(days=29)) == []
    with pytest.raises(MemoryConflict):
        await store.decide(shared.owner, decision.id, "approve", None, NOW + timedelta(days=30))
    (expired,) = await store.proposals(shared.owner, GROUP, "expired", NOW)
    assert expired.id == decision.id
    assert (await store.spaces(shared.owner, NOW))[0].memory_count == 1
    with psycopg.connect(shared.admin) as audit:
        assert audit.execute(
            "SELECT op FROM public.memory_lineage WHERE owner_id=%s AND memory_id=%s",
            (GROUP, copied.result_memory_id),
        ).fetchall() == [("approve",)]
        event_rows = audit.execute(
            """SELECT type,payload FROM public.events WHERE owner_id=%s AND type IN
            ('memory.shared','memory.proposal.created','memory.proposal.decided')""",
            (OWNER,),
        ).fetchall()
    assert any(kind == "memory.shared" for kind, _ in event_rows)
    assert all(
        event.keys() <= {"group_id", "memory_id", "proposal_id", "user_id"}
        for kind, event in event_rows
        if kind.startswith("memory.")
    )


@pytest.mark.integration
async def test_bot_reads_follow_policy_and_live_membership(shared: Shared) -> None:
    store = shared.store
    rules = await store.put_rules(
        shared.owner, GROUP, SpaceRules(submit="direct", reader_policy="members_bots"), NOW
    )
    pending = await store.submit(
        shared.owner, replace(draft(rules.version), source_memory_id=SOURCE, source_version=1), NOW
    )
    assert pending.state == "approved" and pending.result_memory_id is not None
    key = pending.result_memory_id
    recall = RecallQuery((f"group:{GROUP}",), "observation", bot_id=ONE, touch=False)
    assert await shared.memory.get(shared.owner, key, bot_id=ONE) is not None
    assert await shared.memory.get(shared.owner, key, bot_id=OTHER) is None
    assert [row.item.id for row in await shared.memory.recall(shared.owner, recall, NOW)] == [key]
    rules = await store.put_rules(
        shared.owner, GROUP, replace(rules, reader_policy="members_only"), NOW
    )
    assert await shared.memory.get(shared.owner, key, bot_id=ONE) is None
    assert await shared.memory.get(shared.owner, key) is not None
    assert await shared.memory.recall(shared.owner, recall, NOW) == []
    await store.put_rules(shared.owner, GROUP, replace(rules, reader_policy="members_bots"), NOW)
    assert await shared.memory.get(shared.owner, key, bot_id=ONE) is not None
    await shared.groups.set_member(shared.owner, GROUP, "g18_editor", "owner", NOW)
    await shared.groups.remove_member(shared.editor, GROUP, OWNER, NOW)
    assert await shared.memory.get(shared.owner, key, bot_id=ONE) is None
    assert await shared.memory.get(shared.owner, key) is None
    assert await shared.memory.get(shared.editor, key) is not None
    assert await shared.memory.recall(shared.owner, recall, NOW) == []


@pytest.mark.integration
async def test_native_owned_run_adds_only_assigned_shared_memory_to_recall_and_compilation(
    shared: Shared,
) -> None:
    root = f"group:{GROUP}"
    project = root + "/project:assigned"
    sibling = root + "/project:sibling"
    other_group = uid(890)
    other_root = f"group:{other_group}"
    other_project = other_root + "/project:separate"
    ctx = background_principal(OWNER).tenant()
    other_ctx = TenantContext(OWNER, (other_group,), (other_group,))
    await shared.groups.create(ctx, other_group, "Separate", NOW)
    try:
        with psycopg.connect(shared.admin) as conn:
            for scope, group in ((project, GROUP), (sibling, GROUP), (other_project, other_group)):
                conn.execute(
                    """INSERT INTO public.scopes(id,owner_kind,owner_id,kind,parent_id)
                    VALUES(%s,'group',%s,'project',%s)""",
                    (scope, group, f"group:{group}"),
                )
            conn.execute(
                """UPDATE public.bots SET tools=ARRAY['memory.recall'],projects=%s,
                permission_mode='{"preset":"custom"}'::jsonb WHERE id=%s""",
                ([project, other_project], ONE),
            )
        clock = FakeClock(NOW)
        events = PostgresEventLog(shared.db, clock)
        bots = PostgresBotStore(shared.db, events)
        source = PostgresContextSource(shared.db)
        workspaces = PostgresWorkspaceStore(shared.db)
        reads = SharedMemoryReads(
            shared.store, shared.groups, PostgresScopeStore(shared.db, events), workspaces, clock
        )
        recall = ContextRecall(source, bots, clock, shared_memory=reads)
        compiler = ContextCompiler(TokenEstimator())
        bot = await bots.get(ctx, ONE)
        assert bot is not None and not ctx.group_ids
        tasks = PostgresTaskStore(shared.db, events)
        draft_task = TaskDraft(
            uid(891),
            bot.id,
            "Inspect",
            {"kind": "user", "id": str(OWNER), "shared_project_id": project},
        )
        await tasks.create(ctx, draft_task, NOW)
        started = await tasks.start_next(ctx, bot.id, uid(892), NOW, user_limit=1)
        assert started is not None
        run = await tasks.claim_run(ctx, started.id, NOW)
        task = await tasks.get(ctx, draft_task.id)
        assert run is not None and task is not None and task.scope_id is None
        call = ToolContext(ctx, bot, task, run)
        request = CompileRequest(
            KnowledgeBoundary(OWNER, bot.scope_id, tuple(bot.projects)),
            NOW,
            "",
            "traceshard",
            8192,
            1024,
        )

        rules = SpaceRules(submit="direct", reader_policy="members_bots")
        first = await shared.store.put_rules(shared.owner, GROUP, rules, NOW)
        other = await shared.store.put_rules(other_ctx, other_group, rules, NOW)
        public = await shared.store.submit(
            shared.owner, replace(draft(first.version), text="The shared traceshard result"), NOW
        )
        foreign = await shared.store.submit(
            other_ctx,
            replace(
                draft(other.version), group_id=other_group, text="A separate workspace traceshard"
            ),
            NOW,
        )
        for key, scope, details in (
            (uid(893), project, "An assigned project traceshard"),
            (uid(894), sibling, "A sibling project traceshard"),
        ):
            await shared.memory.remember(
                shared.owner, MemoryDraft(key, scope, "fact", details), NOW
            )
        expected = public.result_memory_id
        assert expected is not None and foreign.result_memory_id is not None
        binding = await reads.bind(call)
        assert binding is not None and binding.tenant.group_ids == (GROUP,)
        assert not binding.tenant.group_write_ids
        allowed = await reads.preload(request, call, source, None)
        assert {piece.id for piece in allowed.candidates} == {expected}
        assert [item.id for item in compiler.compile(allowed).included] == [expected]
        assert not allowed.boundary.proximity(root)
        result = await recall(call, {"query": "traceshard"})
        assert result.recall is not None and [p.id for p in result.recall.pieces] == [expected]
        assert not call.tenant.group_ids and not call.readable(root)
        excluded_project = await recall(call, {"query": "traceshard", "scope": other_project})
        assert excluded_project.recall is not None and not excluded_project.recall.pieces

        for denied in (
            replace(
                call,
                task=replace(task, created_by={**task.created_by, "shared_project_id": sibling}),
            ),
            replace(call, task=replace(task, scope_id=f"{ROOT}/domain:learning")),
            replace(call, bot=replace(bot, tools=[])),
            replace(call, trust="untrusted"),
            replace(call, tainted_by=("file:untrusted",)),
            replace(call, run=replace(run, tainted_by=("file:untrusted",))),
            replace(
                call,
                bot=replace(
                    bot,
                    permission_mode={
                        "preset": "custom",
                        "rules": [{"class": "read", "decision": "deny", "scope": root}],
                    },
                ),
            ),
            replace(
                call,
                bot=replace(
                    bot,
                    permission_mode={
                        "preset": "custom",
                        "rules": [{"class": "read", "decision": "deny", "scope": project}],
                    },
                ),
            ),
        ):
            assert await reads.preload(request, denied, source, None) == request
        alternate = await reads.bind(
            replace(
                call,
                task=replace(
                    task, created_by={**task.created_by, "shared_project_id": other_project}
                ),
            )
        )
        assert alternate is not None and alternate.root == other_root
        with psycopg.connect(shared.admin) as conn:
            conn.execute("UPDATE public.scopes SET status='archived' WHERE id=%s", (project,))
        assert await reads.preload(request, call, source, None) == request
        with psycopg.connect(shared.admin) as conn:
            conn.execute("UPDATE public.scopes SET status='active' WHERE id=%s", (project,))

        research, *rest = defaults()
        await workspaces.ensure(
            ctx, (replace(research, settings={"memory.read_scopes": [project]}), *rest), NOW
        )
        assert await reads.preload(request, call, source, None) == request
        excluded = await recall(call, {"query": "traceshard"})
        assert excluded.recall is not None and not excluded.recall.pieces
        await workspaces.update(
            ctx, replace(research, settings={"memory.read_scopes": [root]}), NOW
        )
        assert await recall.legacy_visible(call, result.recall)

        first = await shared.store.put_rules(
            shared.owner, GROUP, replace(first, reader_policy="members_only"), NOW
        )
        assert await reads.preload(request, call, source, None) == request
        assert not await recall.legacy_visible(call, result.recall)
        await shared.store.put_rules(
            shared.owner, GROUP, replace(first, reader_policy="members_bots"), NOW
        )
        assert await recall.legacy_visible(call, result.recall)
        await shared.groups.set_member(shared.owner, GROUP, "g18_editor", "owner", NOW)
        await shared.groups.remove_member(shared.editor, GROUP, OWNER, NOW)
        assert await reads.preload(request, call, source, None) == request
        assert not await recall.legacy_visible(call, result.recall)
        assert not (await recall.refresh(ctx, allowed.boundary, result.recall)).pieces
    finally:
        with psycopg.connect(shared.admin) as conn:
            conn.execute("DELETE FROM public.runs WHERE owner_id=%s AND id=%s", (OWNER, uid(892)))
            conn.execute("DELETE FROM public.tasks WHERE owner_id=%s AND id=%s", (OWNER, uid(891)))
            conn.execute("DELETE FROM public.workspaces WHERE owner_id=%s", (OWNER,))
            conn.execute("DELETE FROM public.memory_proposals WHERE owner_id=%s", (other_group,))
            conn.execute("DELETE FROM public.memory_space_rules WHERE owner_id=%s", (other_group,))
            conn.execute("DELETE FROM public.memory_items WHERE owner_id=%s", (other_group,))


@pytest.mark.integration
def test_migration_preserves_old_group_memory_and_guards_rollback(
    database_urls: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = Config(str(REPO_ROOT / "alembic.ini"))
    group_scope = f"group:{GROUP}"
    with isolated_database(database_urls) as db:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", db.owner)
        command.upgrade(config, "0087")
        with psycopg.connect(db.admin) as conn:
            conn.execute(
                "INSERT INTO public.groups (id,owner_id,name,created_by,created_at,updated_at)"
                " VALUES (%s,%s,'Existing',%s,%s,%s)",
                (GROUP, GROUP, OWNER, NOW, NOW),
            )
            conn.execute(
                "INSERT INTO public.scopes(id,owner_kind,owner_id,kind)"
                " VALUES(%s,'group',%s,'group')",
                (group_scope, GROUP),
            )
            conn.execute(
                "INSERT INTO public.memory_items(id,owner_kind,owner_id,scope_id,kind,content,"
                "created_at,updated_at) VALUES(%s,'group',%s,%s,'fact','Legacy group memory',%s,%s)",
                (SOURCE, GROUP, group_scope, NOW, NOW),
            )
        command.upgrade(config, "0088")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute(
                "SELECT content,shared_from FROM public.memory_items WHERE id=%s", (SOURCE,)
            ).fetchone() == ("Legacy group memory", None)
        command.downgrade(config, "0087")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute("SELECT to_regclass('public.memory_proposals')").fetchone() == (
                None,
            )
            assert conn.execute(
                "SELECT content FROM public.memory_items WHERE id=%s", (SOURCE,)
            ).fetchone() == ("Legacy group memory",)
        command.upgrade(config, "0088")
        with psycopg.connect(db.admin) as conn:
            conn.execute(
                """INSERT INTO public.memory_space_rules
                    (owner_id,group_id,submit,admin_kinds,forbidden_sensitivity,redact,
                    reader_policy,version,updated_at)
                VALUES (%s,%s,'direct','{}','{sensitive}',true,'members_only',1,%s)""",
                (GROUP, GROUP, NOW),
            )
        with pytest.raises(RuntimeError, match="Restore a matching snapshot"):
            command.downgrade(config, "0087")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute("SELECT version_num FROM public.alembic_version").fetchone() == (
                "0088",
            )
            assert conn.execute(
                "SELECT reader_policy FROM public.memory_space_rules WHERE owner_id=%s", (GROUP,)
            ).fetchone() == ("members_only",)
