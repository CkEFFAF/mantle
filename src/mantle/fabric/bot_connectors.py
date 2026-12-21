"""Owner-managed MCP bindings. Resolving a binding never authorizes a network call."""

from dataclasses import dataclass
from uuid import UUID

from mantle.core.executor import in_placement
from mantle.core.permissions import ActionClass, Verdict
from mantle.core.protocol import IdSource
from mantle.core.tenancy import TenantContext
from mantle.substrate.bot_connectors_protocol import (
    BotConnectorConflict,
    BotConnectorGrant,
    BotConnectorNotFound,
    BotConnectorStore,
    ConnectorPreview,
    InvalidBotConnector,
)
from mantle.substrate.bots_protocol import Bot, BotStore, bot_scope
from mantle.substrate.connectors_protocol import Connector, ConnectorStore, ConnectorTool
from mantle.substrate.workspaces_protocol import Workspace, WorkspaceStore


@dataclass(frozen=True, slots=True)
class ToolBinding:
    """An immutable identity for policy checks, never a bearer capability."""

    bot_id: UUID
    bot_version: int
    scope_id: str
    workspace_id: UUID
    workspace_version: int
    connector_id: UUID
    connector_version: int
    grant_id: UUID
    tool: ConnectorTool
    action_class: ActionClass
    decision: Verdict | None
    target_device: UUID | None = None


def _matches(ctx: TenantContext, workspace: Workspace, bot: Bot, scope_id: str | None) -> bool:
    root = f"user:{ctx.user_id}"
    if workspace.scope_id != f"{root}/domain:{workspace.key}":
        return False
    member = next((b for b in workspace.bots if b.bot_id == bot.id), None)
    if member is None:
        return False
    if scope_id is None:
        # Configuration needs one shared workspace. It grants no project membership.
        return True
    if scope_id in (root, bot.scope_id):
        return member.primary
    if scope_id == workspace.scope_id:
        return True
    # A project must be assigned explicitly. Never infer a grant from a common prefix.
    return scope_id.startswith(workspace.scope_id + "/project:") and scope_id in bot.projects


class BotConnectorService:
    def __init__(
        self,
        grants: BotConnectorStore,
        bots: BotStore,
        connectors: ConnectorStore,
        workspaces: WorkspaceStore,
        ids: IdSource,
    ) -> None:
        self._grants = grants
        self._bots = bots
        self._connectors = connectors
        self._workspaces = workspaces
        self._ids = ids

    async def _bot(self, ctx: TenantContext, bot_id: UUID) -> Bot:
        bot = await self._bots.get(ctx, bot_id)
        if bot is None or bot.id != bot_id or bot.scope_id != bot_scope(ctx.user_id, bot.slug):
            raise BotConnectorNotFound
        return bot

    async def _connector(self, ctx: TenantContext, connector_id: UUID) -> Connector:
        item = await self._connectors.get(ctx, connector_id)
        if (
            item is None
            or item.id != connector_id
            or item.owner.kind != "user"
            or item.owner.id != ctx.user_id
        ):
            raise BotConnectorNotFound
        return item

    async def list_grants(self, ctx: TenantContext, bot_id: UUID) -> list[BotConnectorGrant]:
        await self._bot(ctx, bot_id)
        # Owners must still be able to revoke a grant after disabling a workspace.
        return await self._grants.list(ctx, bot_id)

    async def bind(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        connector_id: UUID,
        *,
        connector_version: int,
        if_grant_id: UUID | None,
        tools: tuple[str, ...],
    ) -> BotConnectorGrant:
        bot = await self._bot(ctx, bot_id)
        item = await self._connector(ctx, connector_id)
        if connector_version != item.version:
            raise BotConnectorConflict
        if item.stdio and not in_placement(
            item.stdio.device_id, bot.home_device, bot.allowed_devices
        ):
            raise InvalidBotConnector
        if item.status != "ok" or not any(
            w.id in item.workspaces and _matches(ctx, w, bot, None)
            for w in await self._workspaces.list_workspaces(ctx)
        ):
            raise InvalidBotConnector
        return await self._grants.put(
            ctx,
            bot_id,
            connector_id,
            grant_id=self._ids(),
            tools=tools,
            connector_version=connector_version,
            if_grant_id=if_grant_id,
        )

    async def revoke(
        self, ctx: TenantContext, bot_id: UUID, connector_id: UUID, *, if_grant_id: UUID
    ) -> None:
        await self._grants.delete(ctx, bot_id, connector_id, if_grant_id=if_grant_id)

    async def resolve(
        self, ctx: TenantContext, bot_id: UUID, scope_id: str, connector_id: UUID, tool_name: str
    ) -> ToolBinding:
        """Read live state for a trusted task scope. Policy, quota and lease are separate gates."""
        bot = await self._bot(ctx, bot_id)
        grant = await self._grants.get(ctx, bot_id, connector_id)
        if (
            bot.status != "active"
            or grant is None
            or grant.bot_id != bot_id
            or grant.connector_id != connector_id
            or (grant.tools and tool_name not in grant.tools)
        ):
            raise BotConnectorNotFound
        item = await self._connector(ctx, connector_id)
        workspaces = await self._workspaces.list_workspaces(ctx)
        return self._binding(ctx, bot, scope_id, grant, item, tool_name, workspaces)

    async def preview(
        self,
        ctx: TenantContext,
        bot: Bot,
        spaces: list[Workspace],
        hosts: frozenset[UUID] = frozenset(),
    ) -> tuple[ConnectorPreview, ...]:
        """Project the same binding checks as the runtime without making a tool call."""
        if bot.scope_id != bot_scope(ctx.user_id, bot.slug) or bot.status != "active":
            return ()
        grants = await self._grants.list(ctx, bot.id)
        if not grants:
            return ()
        items = {item.id: item for item in await self._connectors.list(ctx)}
        result = []
        for grant in grants:
            item = items.get(grant.connector_id)
            if not item or item.owner.kind != "user" or item.owner.id != ctx.user_id:
                continue
            if item.stdio and item.stdio.device_id not in hosts:
                continue
            for workspace in spaces:
                if workspace.id not in item.workspaces:
                    continue
                for tool in item.tools:
                    try:
                        binding = self._binding(
                            ctx, bot, workspace.scope_id, grant, item, tool.name, spaces
                        )
                    except BotConnectorNotFound:
                        continue
                    result.append(
                        ConnectorPreview(
                            workspace.id,
                            item.id,
                            item.name,
                            tool.name,
                            binding.action_class,
                            binding.decision,
                        )
                    )
        return tuple(result)

    async def available(
        self, ctx: TenantContext, bot_id: UUID, scope_id: str
    ) -> tuple[ToolBinding, ...]:
        """Run-local catalog from reviewed metadata only. Never discover tools here."""
        grants = await self._grants.list(ctx, bot_id)
        if not grants:
            return ()
        bot = await self._bot(ctx, bot_id)
        workspaces = await self._workspaces.list_workspaces(ctx)
        bindings = []
        for grant in grants:
            try:
                item = await self._connector(ctx, grant.connector_id)
            except BotConnectorNotFound:
                continue
            for tool in item.tools:
                try:
                    bindings.append(
                        self._binding(ctx, bot, scope_id, grant, item, tool.name, workspaces)
                    )
                except BotConnectorNotFound:
                    continue
        return tuple(bindings)

    @staticmethod
    def _binding(
        ctx: TenantContext,
        bot: Bot,
        scope_id: str,
        grant: BotConnectorGrant,
        item: Connector,
        tool_name: str,
        workspaces: list[Workspace],
    ) -> ToolBinding:
        policy = item.tool_policy.get(tool_name)
        tool = next((entry for entry in item.tools if entry.name == tool_name), None)
        if (
            bot.status != "active"
            or (
                item.stdio is not None
                and not in_placement(item.stdio.device_id, bot.home_device, bot.allowed_devices)
            )
            or grant.bot_id != bot.id
            or grant.connector_id != item.id
            or (grant.tools and tool_name not in grant.tools)
            or item.status != "ok"
            or tool is None
            or policy is None
            or not policy.enabled
            or policy.action_class is None
            or policy.decision == "deny"
        ):
            raise BotConnectorNotFound
        matches = [
            w for w in workspaces if w.id in item.workspaces and _matches(ctx, w, bot, scope_id)
        ]
        if len(matches) != 1:
            raise BotConnectorNotFound
        workspace = matches[0]
        return ToolBinding(
            bot.id,
            bot.version,
            scope_id,
            workspace.id,
            workspace.version,
            item.id,
            item.version,
            grant.grant_id,
            tool,
            policy.action_class,
            policy.decision,
            item.stdio.device_id if item.stdio else None,
        )

    async def recheck(self, ctx: TenantContext, binding: ToolBinding) -> None:
        current = await self.resolve(
            ctx, binding.bot_id, binding.scope_id, binding.connector_id, binding.tool.name
        )
        if current != binding:
            raise BotConnectorNotFound
