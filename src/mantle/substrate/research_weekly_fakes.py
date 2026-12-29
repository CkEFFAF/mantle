"""In-memory weekly report. Runs, findings and metrics belong to other stores, so a test puts them
in ``materials`` and ``metrics``."""

from collections.abc import Collection
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from statistics import fmean
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork
from .research_reports_protocol import report_scope
from .research_weekly_protocol import (
    MAX_ISSUES,
    PARTS,
    SETTLED,
    InvalidWeekly,
    Issue,
    Value,
    WeeklyNotFound,
    WeekMaterial,
)


class InMemoryWeeklyStore:
    def __init__(self) -> None:
        self.zones: dict[UUID, str] = {}
        self.materials: dict[tuple[UUID, str], WeekMaterial] = {}
        self.metrics: dict[UUID, dict[str, dict[int, float]]] = {}
        self.rows: dict[tuple[UUID, UUID], Issue] = {}

    async def timezone(self, ctx: TenantContext) -> str:
        return self.zones.get(ctx.user_id, "UTC")

    async def issues(self, ctx: TenantContext, scope_id: str) -> list[Issue]:
        rows = [
            deepcopy(row)
            for (owner, _), row in self.rows.items()
            if owner == ctx.user_id and row.scope_id == scope_id
        ]
        return sorted(rows, key=lambda r: r.period_end, reverse=True)[:MAX_ISSUES]

    async def get(self, ctx: TenantContext, issue_id: UUID) -> Issue:
        try:
            return deepcopy(self.rows[ctx.user_id, issue_id])
        except KeyError:
            raise WeeklyNotFound from None

    async def save(
        self, ctx: TenantContext, issue: Issue, now: datetime, *, work: UnitOfWork | None = None
    ) -> Issue:
        report_scope(ctx, issue.scope_id)
        old = next(
            (r for r in await self.issues(ctx, issue.scope_id) if r.period_end == issue.period_end),
            None,
        )
        if old is None:
            saved = replace(issue, parts={}, done_at=None, created_at=now, updated_at=now)
        else:
            saved = replace(
                old,
                period_start=issue.period_start,
                data=issue.data,
                task_id=issue.task_id or old.task_id,
                started_at=issue.started_at or old.started_at,
                done_at=None if issue.task_id else old.done_at,
                updated_at=now,
            )
        self.rows[ctx.user_id, saved.id] = deepcopy(saved)
        return saved

    async def write(
        self,
        ctx: TenantContext,
        issue_id: UUID,
        part: str,
        content: JsonObject,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Issue:
        if part not in PARTS:
            raise InvalidWeekly("part")
        old = await self.get(ctx, issue_id)
        saved = replace(
            old,
            parts={**old.parts, part: deepcopy(content)},
            updated_at=now,
            done_at=now if part == "summary" else old.done_at,
        )
        self.rows[ctx.user_id, issue_id] = deepcopy(saved)
        return saved

    async def material(
        self, ctx: TenantContext, scope_id: str, start: datetime, end: datetime
    ) -> WeekMaterial:
        return self.materials.get((ctx.user_id, scope_id), WeekMaterial())

    async def values(
        self,
        ctx: TenantContext,
        runs: Collection[UUID],
        primary: str,
        keys: Collection[str],
        *,
        lower: bool = False,
    ) -> dict[UUID, list[Value]]:
        found = {}
        for run in runs:
            logged = self.metrics.get(run, {})
            if not (line := logged.get(primary)):
                continue
            since = min(line) + SETTLED * (max(line) - min(line))
            step = min(
                (s for s in line if s >= since), key=lambda s: (line[s] if lower else -line[s], s)
            )
            found[run] = [
                Value(
                    k, step, logged[k][step], fmean(v for s, v in logged[k].items() if s >= since)
                )
                for k in sorted(keys)
                if step in logged.get(k, {})
            ]
        return found
