"""In-memory automation level with the same behaviour as the PostgreSQL store. Runs and changes
belong to other stores, so a test puts them in ``runs`` and ``written``."""

from collections.abc import Collection
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork
from .research_automation_protocol import (
    MAX_CHANGES,
    MAX_RUNS,
    AutoChange,
    Automation,
    AutomationConflict,
    EndedRun,
    InvalidAutomation,
    Work,
    WorkKind,
    WorkOutcome,
    check_automation,
)


class InMemoryAutomationStore:
    def __init__(self, bots: Collection[tuple[UUID, UUID]] = ()) -> None:
        self.bots = set(bots)
        """``(owner, bot)``: whose bots exist."""
        self.rows: dict[UUID, Automation] = {}
        self.runs: dict[tuple[UUID, str], list[EndedRun]] = {}
        self.attended: set[UUID] = set()
        self.written: dict[tuple[UUID, str], list[AutoChange]] = {}
        self.work: dict[tuple[UUID, str, WorkKind, str], Work] = {}

    async def get(self, ctx: TenantContext) -> Automation:
        return self.rows.get(ctx.user_id, Automation())

    async def save(self, ctx: TenantContext, said: Automation, now: datetime) -> Automation:
        check_automation(said)
        for bot in (said.analyst_id, said.reviewer_id):
            if bot is not None and (ctx.user_id, bot) not in self.bots:
                raise InvalidAutomation("bot")
        old = await self.get(ctx)
        if old.version != said.version:
            raise AutomationConflict
        since = old.since if old.version and old.level == said.level else now
        saved = replace(said, since=since, version=said.version + 1)
        self.rows[ctx.user_id] = saved
        return saved

    async def unattended(
        self, ctx: TenantContext, scope_id: str, start: datetime, end: datetime
    ) -> list[EndedRun]:
        return [
            run
            for run in self._ended(ctx, scope_id, start, end)
            if run.end_reason != "stopped_by_user"
            and run.id not in self.attended
            and (ctx.user_id, scope_id, "analysis", str(run.id)) not in self.work
        ][:MAX_RUNS]

    def _ended(
        self, ctx: TenantContext, scope_id: str, start: datetime, end: datetime
    ) -> list[EndedRun]:
        rows = self.runs.get((ctx.user_id, scope_id), [])
        found = [run for run in rows if start <= run.ended_at < end]
        return sorted(found, key=lambda run: (run.ended_at, run.id))

    async def ended(
        self, ctx: TenantContext, scope_id: str, start: datetime, end: datetime
    ) -> list[EndedRun]:
        return self._ended(ctx, scope_id, start, end)[:MAX_CHANGES]

    async def changes(
        self, ctx: TenantContext, scope_id: str, start: datetime, end: datetime, but: UUID
    ) -> list[AutoChange]:
        rows = self.written.get((ctx.user_id, scope_id), [])
        found = [row for row in rows if start <= row.at < end and row.bot_id != but]
        return sorted(found, key=lambda row: row.at)[:MAX_CHANGES]

    async def claim(
        self,
        ctx: TenantContext,
        scope_id: str,
        kind: WorkKind,
        keys: Collection[str],
        outcome: WorkOutcome,
        task_id: UUID | None,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> list[str]:
        fresh = []
        for key in sorted(set(keys)):
            at = (ctx.user_id, scope_id, kind, key)
            if at not in self.work:
                self.work[at] = Work(scope_id, kind, key, outcome, task_id, now)
                fresh.append(key)
        return fresh

    async def recent(
        self, ctx: TenantContext, *, kind: WorkKind | None = None, since: datetime
    ) -> list[Work]:
        rows = [
            row
            for (owner, _, k, _), row in self.work.items()
            if owner == ctx.user_id and kind in (None, k) and row.at >= since
        ]
        return sorted(rows, key=lambda r: (-r.at.timestamp(), r.scope_id, r.key))[:1000]
