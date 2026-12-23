"""Read-only automation projections for the workspace switcher (m35 W-03)."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

type AutomationSource = Literal["trigger", "routine", "reminder", "research_rule"]
type AutomationKind = Literal["schedule", "absence", "webhook", "event", "remind"]


@dataclass(frozen=True, slots=True)
class AutomationItem:
    """Only display metadata. No templates, expressions, notes, payloads or actions."""

    id: UUID
    bot_id: UUID | None
    source: AutomationSource
    kind: AutomationKind
    name: str
    enabled: bool
    next_fire_at: datetime | None
    last_fired_at: datetime | None
    last_result: str | None
    failure_streak: int


@dataclass(frozen=True, slots=True)
class AutomationSnapshot:
    workspace: UUID | None
    key: str | None
    bot_ids: tuple[UUID, ...]
    items: tuple[AutomationItem, ...]


class AutomationOverviewStore(Protocol):
    async def overview(self, ctx: TenantContext, workspace: str | None) -> AutomationSnapshot:
        """Read one consistent snapshot. Raise workspaces_protocol.NotFound for unknown workspaces."""
        ...
