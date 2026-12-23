"""In-memory report store with the same per-owner idempotency and embed checks."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .research_reports_protocol import (
    DraftRef,
    InvalidReport,
    Report,
    ReportMaterial,
    ReportNotFound,
    check_report,
    report_scope,
)


class InMemoryReportStore:
    def __init__(self) -> None:
        self.zones: dict[UUID, str] = {}
        self.materials: dict[tuple[UUID, str, datetime, datetime], ReportMaterial] = {}
        self.documents: set[tuple[UUID, str, UUID]] = set()
        self.targets: dict[tuple[UUID, str, str, str], DraftRef] = {}
        self.notices: list[tuple[str, UUID]] = []
        self._reports: dict[tuple[UUID, str, datetime, int], Report] = {}
        self._links: dict[tuple[UUID, str, UUID], tuple[DraftRef, ...]] = {}
        self._stale: set[tuple[UUID, UUID]] = set()

    async def timezone(self, ctx: TenantContext) -> str:
        return self.zones.get(ctx.user_id, "UTC")

    async def reports(
        self, ctx: TenantContext, scope_id: str, period_start: datetime | None = None
    ) -> list[Report]:
        rows = [
            row
            for (owner, scope, start, _), row in self._reports.items()
            if (owner, scope) == (ctx.user_id, scope_id)
            and (period_start is None or start == period_start)
        ]
        return sorted(rows, key=lambda r: (r.period_start, r.template_version), reverse=True)[:100]

    async def save_report(
        self, ctx: TenantContext, report: Report, *, replace_existing: bool = False
    ) -> Report:
        check_report(ctx, report)
        key = (ctx.user_id, report.scope_id, report.period_start, report.template_version)
        current = self._reports.get(key)
        if current is not None:
            if not replace_existing or current.created_at >= report.created_at:
                return current
            report = replace(report, id=current.id)
        elif any(
            owner == ctx.user_id and r.id == report.id for (owner, *_), r in self._reports.items()
        ):
            raise InvalidReport("id")
        self._reports[key] = report
        self.notices.append(("research.report.ready", report.id))
        return report

    async def material(
        self, ctx: TenantContext, scope_id: str, start: datetime, end: datetime
    ) -> ReportMaterial:
        if end <= start:
            raise InvalidReport("period")
        return deepcopy(self.materials.get((ctx.user_id, scope_id, start, end), ReportMaterial()))

    async def resolve_ref(
        self, ctx: TenantContext, scope_id: str, kind: str, code: str
    ) -> DraftRef | None:
        return self.targets.get((ctx.user_id, scope_id, kind, code))

    async def draft_refs(
        self, ctx: TenantContext, scope_id: str, doc_id: UUID
    ) -> tuple[DraftRef, ...]:
        key = (ctx.user_id, scope_id, doc_id)
        if key not in self.documents:
            raise ReportNotFound
        return self._links.get(key, ())

    async def set_refs(
        self,
        ctx: TenantContext,
        scope_id: str,
        doc_id: UUID,
        refs: tuple[DraftRef, ...],
        now: datetime,
    ) -> None:
        report_scope(ctx, scope_id)
        key = (ctx.user_id, scope_id, doc_id)
        valid = {r for (owner, scope, _, _), r in self.targets.items() if (owner, scope) == key[:2]}
        if key not in self.documents or not valid.issuperset(refs):
            raise ReportNotFound
        self._links[key] = tuple(sorted(set(refs), key=lambda r: (r.kind, r.id)))

    async def embedded_snapshots(self, ctx: TenantContext, scope_id: str) -> list[UUID]:
        return sorted(
            {
                r.id
                for key, refs in self._links.items()
                if key in self.documents and key[:2] == (ctx.user_id, scope_id)
                for r in refs
                if r.kind == "snapshot" and (ctx.user_id, r.id) not in self._stale
            }
        )

    async def mark_stale(
        self, ctx: TenantContext, scope_id: str, snapshot_id: UUID, now: datetime
    ) -> bool:
        if snapshot_id not in await self.embedded_snapshots(ctx, scope_id):
            return False
        self._stale.add((ctx.user_id, snapshot_id))
        self.notices.append(("research.snapshot.stale", snapshot_id))
        return True
