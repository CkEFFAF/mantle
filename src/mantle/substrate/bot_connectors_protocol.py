"""Personal Bot grants to use a connector's currently enabled tools."""

import re
from collections.abc import Collection
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

from mantle.core import context
from mantle.core.permissions import ActionClass, Verdict
from mantle.core.tenancy import TenantContext

from .connectors_protocol import MAX_TOOLS, TOOL_NAME
from .events_protocol import EventActor, EventDraft
from .protocol import Owner

_TOOL_NAME = re.compile(TOOL_NAME)


class BotConnectorNotFound(LookupError):
    """The Bot, connector or binding does not exist for the current owner."""


class BotConnectorConflict(RuntimeError):
    """The connector version or binding identity no longer matches."""


class InvalidBotConnector(ValueError):
    """The selected tools are invalid or no longer enabled."""


@dataclass(frozen=True, slots=True)
class BotConnectorGrant:
    bot_id: UUID
    connector_id: UUID
    grant_id: UUID
    tools: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ConnectorPreview:
    """Reviewed tools in one workspace, without schemas, credentials or invocation handles."""

    workspace_id: UUID
    connector_id: UUID
    name: str
    tool: str
    action_class: ActionClass
    decision: Verdict | None


class BotConnectorStore(Protocol):
    async def list(self, ctx: TenantContext, bot_id: UUID) -> list[BotConnectorGrant]: ...

    async def get(
        self, ctx: TenantContext, bot_id: UUID, connector_id: UUID
    ) -> BotConnectorGrant | None: ...

    async def put(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        connector_id: UUID,
        *,
        grant_id: UUID,
        tools: tuple[str, ...],
        connector_version: int,
        if_grant_id: UUID | None,
    ) -> BotConnectorGrant:
        """Use a freshly generated ID, also when recreating a deleted grant.

        None creates only. A supplied identity replaces only that exact grant.
        An empty tool tuple means all currently enabled tools.
        """
        ...

    async def delete(
        self, ctx: TenantContext, bot_id: UUID, connector_id: UUID, *, if_grant_id: UUID
    ) -> None: ...


def validate_grant_tools(tools: tuple[str, ...], enabled_tools: Collection[str]) -> tuple[str, ...]:
    if (
        len(tools) > MAX_TOOLS
        or any(not isinstance(tool, str) or not _TOOL_NAME.fullmatch(tool) for tool in tools)
        or len(set(tools)) != len(tools)
    ):
        raise InvalidBotConnector("Invalid connector tool selection")
    if not set(tools).issubset(enabled_tools):
        raise InvalidBotConnector("Selected connector tools must be enabled")
    return tuple(sorted(tools))


def grant_event(
    ctx: TenantContext,
    bot_id: UUID,
    connector_id: UUID,
    grant_id: UUID,
    operation: Literal["created", "replaced", "revoked"],
) -> EventDraft:
    request_id = context.request_id.get()
    return EventDraft(
        Owner.user(ctx.user_id),
        EventActor("user", ctx.user_id, "session"),
        "bot.connector.changed",
        {
            "bot_id": str(bot_id),
            "connector_id": str(connector_id),
            "grant_id": str(grant_id),
            "operation": operation,
        },
        request_id=UUID(request_id) if request_id else None,
    )
