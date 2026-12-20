"""Summarise automation for one workspace or the caller's whole account (W-03)."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import overload
from uuid import UUID

from mantle.core.tenancy import TenantContext
from mantle.substrate.automation_overview_protocol import (
    AutomationItem,
    AutomationOverviewStore,
)
from mantle.substrate.workspaces_protocol import BUILTINS, CUSTOM_KEY, InvalidSetting


@dataclass(frozen=True, slots=True)
class Activity:
    schedule: int
    remind: int
    event: int
    next_fire_at: datetime | None
    last_fired_at: datetime | None
    last_result: str | None
    failure_streak: int


@dataclass(frozen=True, slots=True)
class BotActivity(Activity):
    bot_id: UUID


@dataclass(frozen=True, slots=True)
class AutomationOverview:
    workspace: UUID | None
    key: str | None
    summary: Activity
    bots: tuple[BotActivity, ...]
    items: tuple[AutomationItem, ...]


@overload
def _summarize(items: tuple[AutomationItem, ...]) -> Activity: ...


@overload
def _summarize(items: list[AutomationItem], bot_id: UUID) -> BotActivity: ...


def _summarize(
    items: tuple[AutomationItem, ...] | list[AutomationItem], bot_id: UUID | None = None
) -> Activity:
    schedule = remind = event = streak = 0
    upcoming: datetime | None = None
    latest: tuple[datetime, int] | None = None
    result = None
    for item in items:
        if item.enabled:
            if item.kind == "schedule":
                schedule += 1
            elif item.kind == "remind":
                remind += 1
            else:
                event += 1
            if item.next_fire_at is not None and (upcoming is None or item.next_fire_at < upcoming):
                upcoming = item.next_fire_at
        # Auto-disabled definitions can still require attention. Streaks belong
        # to individual definitions, so never sum unrelated failures.
        streak = max(streak, item.failure_streak)
        if item.last_fired_at is not None:
            key = (item.last_fired_at, item.id.int)
            if latest is None or key > latest:
                latest = key
                result = item.last_result
    last = latest[0] if latest else None
    if bot_id is None:
        return Activity(schedule, remind, event, upcoming, last, result, streak)
    return BotActivity(schedule, remind, event, upcoming, last, result, streak, bot_id)


def _validate(workspace: str | None) -> str | None:
    if workspace is None or workspace in BUILTINS or CUSTOM_KEY.fullmatch(workspace):
        return workspace
    try:
        value = UUID(workspace)
    except ValueError:
        raise InvalidSetting from None
    if str(value) != workspace.lower():
        raise InvalidSetting
    return str(value)


class AutomationOverviewService:
    def __init__(self, store: AutomationOverviewStore) -> None:
        self.store = store

    async def overview(self, ctx: TenantContext, workspace: str | None) -> AutomationOverview:
        snapshot = await self.store.overview(ctx, _validate(workspace))
        by_bot: dict[UUID, list[AutomationItem]] = defaultdict(list)
        for item in snapshot.items:
            if item.bot_id is not None:
                by_bot[item.bot_id].append(item)
        return AutomationOverview(
            snapshot.workspace,
            snapshot.key,
            _summarize(snapshot.items),
            tuple(_summarize(by_bot[bot_id], bot_id) for bot_id in snapshot.bot_ids),
            snapshot.items,
        )
