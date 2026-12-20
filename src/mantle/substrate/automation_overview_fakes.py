"""Workspace lookup over seeded per-source display rows."""

from dataclasses import dataclass, field, replace
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .automation_overview_protocol import AutomationItem, AutomationSnapshot
from .workspaces_protocol import NotFound


@dataclass(slots=True)
class InMemoryAutomationOverviewStore:
    spaces: dict[tuple[UUID, UUID], str] = field(default_factory=dict)
    bots: set[tuple[UUID, UUID]] = field(default_factory=set)
    memberships: set[tuple[UUID, UUID, UUID]] = field(default_factory=set)
    positions: dict[tuple[UUID, UUID, UUID], int] = field(default_factory=dict)
    items: list[tuple[UUID, AutomationItem]] = field(default_factory=list)
    scopes: dict[tuple[UUID, UUID], str] = field(default_factory=dict)

    async def overview(self, ctx: TenantContext, workspace: str | None) -> AutomationSnapshot:
        owner = ctx.user_id
        wid = None
        key = None
        if workspace is not None:
            for (user, space), label in self.spaces.items():
                if user == owner and workspace in (str(space), label):
                    wid, key = space, label
                    break
            else:
                raise NotFound
        members = sorted(b for u, b in self.bots if u == owner)
        if wid is not None:
            members = [b for b in members if (owner, wid, b) in self.memberships]
            members.sort(key=lambda b: self.positions.get((owner, wid, b), 0))
        rows = []
        history: dict[UUID, AutomationItem] = {}
        for user, item in self.items:
            if user != owner or (item.bot_id is not None and item.bot_id not in members):
                continue
            if item.source == "routine" and key not in (None, "daily"):
                continue
            if key and item.source in ("reminder", "research_rule"):
                scope = self.scopes.get((owner, item.id), "")
                if not scope.startswith(f"user:{owner}/domain:{key}/project:"):
                    continue
            if not item.enabled:
                item = replace(item, next_fire_at=None)
            if item.source == "reminder":
                item = replace(item, name="Bot 自提醒")
                if not item.enabled:
                    if item.bot_id is None or item.last_fired_at is None:
                        continue
                    prior = history.get(item.bot_id)
                    if (
                        prior is None
                        or prior.last_fired_at is None
                        or (item.last_fired_at, item.id) > (prior.last_fired_at, prior.id)
                    ):
                        history[item.bot_id] = item
                    continue
            rows.append(item)
        rows.extend(history.values())
        rows.sort(key=lambda row: (row.source, row.id))
        return AutomationSnapshot(wid, key, tuple(members), tuple(rows))
