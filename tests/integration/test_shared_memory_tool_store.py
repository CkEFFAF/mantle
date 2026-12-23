"""Persist a real owner-only task, bind the group inside a live native Bot proposal."""

from dataclasses import replace
from datetime import timedelta
from itertools import count

import psycopg
import pytest
from test_group_store import OWNER
from test_group_store import group_db as group_db
from test_memory_spaces_store import GROUP, Shared
from test_memory_spaces_store import shared as shared
from test_workspace_store import NOW, ONE, uid
from test_workspace_store import workspace_db as workspace_db

from mantle.auth.principal import background_principal
from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.gateway.shared_memory import proposal_tool
from mantle.runtime.shared_memory_policy import PROPOSE_SHARED
from mantle.runtime.tools import ToolContext, ToolError
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_protocol import BotChanges
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory_spaces_protocol import SpaceRules
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import TaskDraft


async def test_propose_only_from_the_project_pinned_to_the_current_lease(shared: Shared) -> None:
    clock = FakeClock(NOW)
    events = PostgresEventLog(shared.db, clock)
    bots = PostgresBotStore(shared.db, events)
    tasks = PostgresTaskStore(shared.db, events)
    scopes = PostgresScopeStore(shared.db, events)
    root = f"group:{GROUP}"
    ctx = background_principal(OWNER).tenant()
    project = await scopes.create(shared.owner, root, "project", "analysis", "Analysis", NOW)
    other = await scopes.create(shared.owner, root, "project", "other", "Other", NOW)
    await shared.store.put_rules(shared.owner, GROUP, SpaceRules(submit="direct"), NOW)
    bot = await bots.update(
        ctx, ONE, BotChanges(projects=(project.id, other.id), tools=(PROPOSE_SHARED,)), None, NOW
    )
    draft = TaskDraft(
        uid(906), ONE, "Review", {"kind": "user", "id": str(OWNER), "shared_project_id": project.id}
    )
    try:
        await tasks.create(ctx, draft, NOW)
        started = await tasks.start_next(ctx, ONE, uid(907), NOW, user_limit=1)
        assert started
        run = await tasks.claim_run(ctx, started.id, NOW)
        task = await tasks.get(ctx, draft.id)
        assert task and run and task.scope_id is None
        call = ToolContext(ctx, bot, task, run, permission_checked=True)
        keys = count(910)
        tool = proposal_tool(
            shared.db, clock, lambda: uid(next(keys)), shared.groups, shared.memory, bots, tasks
        )
        args: JsonObject = {"kind": "fact", "text": "A confirmed result for the project"}
        forged = replace(
            call, task=replace(task, created_by={**task.created_by, "shared_project_id": other.id})
        )
        with pytest.raises(ToolError, match="proposal unavailable"):
            await tool.handler(forged, args)
        assert await shared.store.proposals(shared.owner, GROUP, None, NOW) == []
        assert (await tool.handler(await tool.prepare(call, args), args)).ok
        (pending,) = await shared.store.proposals(shared.owner, GROUP, None, NOW)
        assert pending.bot_id == ONE and pending.approval == "self_confirm"
        assert pending.state == "pending" and pending.result_memory_id is None
        clock.advance(timedelta(minutes=10))
        with pytest.raises(ToolError, match="proposal unavailable"):
            await tool.handler(call, args)
        assert len(await shared.store.proposals(shared.owner, GROUP, None, clock.now())) == 1
    finally:
        with psycopg.connect(shared.admin) as conn:
            conn.execute("DELETE FROM public.runs WHERE owner_id=%s AND id=%s", (OWNER, uid(907)))
            conn.execute("DELETE FROM public.tasks WHERE owner_id=%s AND id=%s", (OWNER, uid(906)))
