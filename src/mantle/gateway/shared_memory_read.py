"""Bind the shared memory root of a native Bot's current assigned project."""

from dataclasses import dataclass, replace
from uuid import UUID

from mantle.auth.principal import background_principal, with_memberships
from mantle.context.protocol import CompileRequest
from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.runtime.permissions import ActionRequest, evaluate
from mantle.runtime.shared_memory_policy import shared_project
from mantle.runtime.tools import ToolContext
from mantle.substrate.context_protocol import ContextPiece, ContextSearch, ContextSource
from mantle.substrate.groups_protocol import GroupStore, Membership
from mantle.substrate.memory_protocol import Embedding, MemoryNotFound
from mantle.substrate.memory_spaces_protocol import MemorySpaceStore
from mantle.substrate.scopes_protocol import ScopeStore
from mantle.substrate.workspaces_protocol import WorkspaceStore


@dataclass(frozen=True, slots=True)
class SharedMemoryRead:
    tenant: TenantContext
    root: str

    async def candidates(
        self, source: ContextSource, search: ContextSearch
    ) -> tuple[ContextPiece, ...]:
        return await source.candidates(
            self.tenant,
            replace(search, roots=(), include_personal=False, exact_memory_scope=self.root),
        )


class SharedMemoryReads:
    def __init__(
        self,
        rules: MemorySpaceStore,
        groups: GroupStore,
        scopes: ScopeStore,
        workspaces: WorkspaceStore,
        clock: Clock,
    ) -> None:
        self._rules = rules
        self._groups = groups
        self._scopes = scopes
        self._workspaces = workspaces
        self._clock = clock

    async def tenant(self, user: UUID, root: str) -> TenantContext | None:
        group = UUID(root.removeprefix("group:"))
        if not any(row.group_id == group for row in await self._groups.memberships(user)):
            return None
        # Project only the verified current membership, with read authority.
        return with_memberships(background_principal(user), (Membership(group, "viewer"),)).tenant()

    async def preload(
        self,
        request: CompileRequest,
        call: ToolContext,
        source: ContextSource,
        embedding: Embedding | None,
    ) -> CompileRequest:
        bound = await self.bind(call)
        if bound is None:
            return request
        candidates = await bound.candidates(
            source,
            ContextSearch(
                (),
                request.query[:2000],
                request.now,
                embedding,
                automatic=True,
                bot_id=call.bot.id,
                run_id=call.run.id,
            ),
        )
        return replace(
            request,
            candidates=(*request.candidates, *candidates),
            boundary=replace(request.boundary, shared_memory_root=bound.root),
        )

    async def bind(self, call: ToolContext) -> SharedMemoryRead | None:
        bot, task, run = call.bot, call.task, call.run
        if "memory.recall" not in bot.tools:
            return None
        project = shared_project(call)
        if project is None:
            return None
        root = project.partition("/")[0]
        group = UUID(root.removeprefix("group:"))
        scope = task.scope_id or project
        now = self._clock.now()
        if any(
            evaluate(bot, ActionRequest(bot.id, run.id, "read", target), now).result != "allow"
            for target in (root, scope)
        ):
            return None
        settings = await self._workspaces.settings_for_bot(call.tenant, bot.id, scope)
        if "memory.read_scopes" not in settings:
            settings = await self._workspaces.settings_for_bot(call.tenant, bot.id)
        if "memory.read_scopes" in settings:
            permitted = settings["memory.read_scopes"]
            if not isinstance(permitted, list) or root not in permitted:
                return None
        tenant = await self.tenant(call.tenant.user_id, root)
        if tenant is None:
            return None
        current_project = await self._scopes.get(tenant, project)
        if (
            current_project is None
            or current_project.kind != "project"
            or current_project.status != "active"
        ):
            return None
        try:
            rules = await self._rules.rules(tenant, group)
        except MemoryNotFound:
            return None
        return SharedMemoryRead(tenant, root) if rules.reader_policy == "members_bots" else None
