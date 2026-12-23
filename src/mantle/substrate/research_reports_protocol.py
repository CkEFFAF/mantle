"""Deterministic weekly report inputs and explicit document embeds (m32 §4.13)."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .research_protocol import InvalidResearch, check_scope

type RefKind = Literal["snapshot", "finding", "claim", "variant"]


class ReportNotFound(LookupError):
    pass


class InvalidReport(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Report:
    id: UUID
    scope_id: str
    period_start: datetime
    period_end: datetime
    template_version: int
    body: str
    sources: tuple[UUID, ...]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class DraftRef:
    kind: RefKind
    id: UUID


@dataclass(frozen=True, slots=True)
class ReportMaterial:
    events: tuple[JsonObject, ...] = ()
    ended: tuple[JsonObject, ...] = ()
    running: tuple[JsonObject, ...] = ()
    findings: tuple[JsonObject, ...] = ()
    open_findings: tuple[JsonObject, ...] = ()
    claims: tuple[JsonObject, ...] = ()
    baselines: tuple[JsonObject, ...] = ()
    queued: tuple[JsonObject, ...] = ()


def report_scope(ctx: TenantContext, scope_id: str) -> None:
    try:
        check_scope(ctx, scope_id)
    except InvalidResearch:
        raise ReportNotFound from None


def check_report(ctx: TenantContext, report: Report) -> None:
    report_scope(ctx, report.scope_id)
    if (
        report.template_version < 1
        or not report.body.strip()
        or len(report.body.encode()) > 1_048_576
        or len(report.sources) > 10_000
        or not all(isinstance(source, UUID) for source in report.sources)
        or report.period_end <= report.period_start
    ):
        raise InvalidReport("report")


class ReportStore(Protocol):
    async def timezone(self, ctx: TenantContext) -> str: ...
    async def reports(
        self, ctx: TenantContext, scope_id: str, period_start: datetime | None = None
    ) -> list[Report]: ...
    async def save_report(
        self, ctx: TenantContext, report: Report, *, replace_existing: bool = False
    ) -> Report: ...
    async def material(
        self, ctx: TenantContext, scope_id: str, start: datetime, end: datetime
    ) -> ReportMaterial: ...
    async def resolve_ref(
        self, ctx: TenantContext, scope_id: str, kind: str, code: str
    ) -> DraftRef | None: ...
    async def draft_refs(
        self, ctx: TenantContext, scope_id: str, doc_id: UUID
    ) -> tuple[DraftRef, ...]: ...
    async def set_refs(
        self,
        ctx: TenantContext,
        scope_id: str,
        doc_id: UUID,
        refs: tuple[DraftRef, ...],
        now: datetime,
    ) -> None: ...
    async def embedded_snapshots(self, ctx: TenantContext, scope_id: str) -> list[UUID]: ...
    async def mark_stale(
        self, ctx: TenantContext, scope_id: str, snapshot_id: UUID, now: datetime
    ) -> bool: ...
