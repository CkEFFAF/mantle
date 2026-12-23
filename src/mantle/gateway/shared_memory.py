"""Bind a group proposal to the native run. Never forward a caller-supplied identity."""

from dataclasses import replace
from uuid import UUID

from mantle.auth.principal import background_principal, with_memberships
from mantle.core.protocol import Clock, IdSource
from mantle.memory.spaces import MemorySpaceService
from mantle.runtime.shared_memory import shared_memory_tool
from mantle.runtime.shared_memory_policy import shared_project
from mantle.runtime.tools import Tool, ToolContext
from mantle.substrate.bots_protocol import BotStore
from mantle.substrate.database import Database
from mantle.substrate.groups_protocol import GroupStore
from mantle.substrate.memory_protocol import MemoryKind, MemoryNotFound, MemoryStore
from mantle.substrate.memory_spaces import PostgresMemorySpaceStore
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.tasks_protocol import TaskStore


def proposal_tool(
    database: Database,
    clock: Clock,
    ids: IdSource,
    groups: GroupStore,
    memory: MemoryStore,
    bots: BotStore,
    tasks: TaskStore,
) -> Tool:
    async def propose(call: ToolContext, group: UUID, kind: MemoryKind, text: str) -> None:
        # A background run starts owner-only. Resolve just the task's group
        # from current membership and recheck it under the publication lock.
        user = call.tenant.user_id
        membership = await groups.memberships(user)
        ctx = with_memberships(
            background_principal(user), (row for row in membership if row.group_id == group)
        ).tenant()
        if group not in ctx.group_write_ids:
            raise MemoryNotFound

        async def verify(unit: UnitOfWork) -> str:
            current = await bots.get(ctx, call.bot.id, work=unit)
            if current != call.bot or not await tasks.check_lease(
                ctx, call.run, clock.now(), work=unit
            ):
                raise MemoryNotFound
            task = await tasks.get(ctx, call.task.id, work=unit, lock=True)
            if task is None:
                raise MemoryNotFound
            project = shared_project(replace(call, task=task))
            if project is None or project != shared_project(call):
                raise MemoryNotFound
            return project

        service = MemorySpaceService(
            PostgresMemorySpaceStore(database, clock, ids, verify_bot=verify),
            memory,
            clock,
            trusted_bot_id=call.bot.id,
        )
        await service.propose(ctx, group, kind, text, bot_id=call.bot.id)

    return shared_memory_tool(propose)
