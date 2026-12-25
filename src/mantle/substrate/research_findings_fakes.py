"""In-memory findings, claims, baselines and test evaluations with the Postgres behaviour."""

from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .research_findings_protocol import (
    Baseline,
    Claim,
    Finding,
    FindingConflict,
    FindingNotFound,
    TestEval,
    check_baseline,
    check_claim,
    check_finding,
)

type _Rows[T] = dict[tuple[UUID, UUID], T]


class InMemoryFindingStore:
    def __init__(self) -> None:
        self._findings: _Rows[Finding] = {}
        self._claims: _Rows[Claim] = {}
        self._baselines: _Rows[Baseline] = {}
        self._evals: _Rows[TestEval] = {}
        self.experiments: set[tuple[UUID, UUID]] = set()
        self.variants: set[tuple[UUID, UUID]] = set()
        self.papers: set[tuple[UUID, str, str, UUID]] = set()

    def _list[T](self, table: _Rows[T], ctx: TenantContext) -> list[T]:
        return [v for (o, _), v in table.items() if o == ctx.user_id]

    def _get[T](self, table: _Rows[T], ctx: TenantContext, key: UUID) -> T:
        try:
            return table[(ctx.user_id, key)]
        except KeyError:
            raise FindingNotFound from None

    def _save[T: Finding | Claim | Baseline](
        self,
        table: _Rows[T],
        ctx: TenantContext,
        row: T,
        now: datetime,
        expected: int | None,
        fixed: dict[str, Any],
    ) -> T:
        key = (ctx.user_id, row.id)
        old = table.get(key)
        if expected is None:
            if old is not None or any(
                r.scope_id == row.scope_id and r.code == row.code for r in self._list(table, ctx)
            ):
                raise FindingConflict(0)
            saved = replace(row, version=1, updated_at=now, **fixed)
        else:
            if old is None:
                raise FindingNotFound
            if old.version != expected:
                raise FindingConflict(old.version)
            keep = {k: getattr(old, k) for k in ("scope_id", "code")}
            saved = replace(
                row,
                version=old.version + 1,
                updated_at=now,
                **keep,
                **{k: getattr(old, k) for k in fixed},
            )
        table[key] = saved
        return saved

    async def findings(self, ctx: TenantContext, scope_id: str | None = None) -> list[Finding]:
        rows = [
            f for f in self._list(self._findings, ctx) if scope_id is None or f.scope_id == scope_id
        ]
        rows.sort(key=lambda f: f.id)
        return sorted(rows, key=lambda f: f.created_at or datetime.min, reverse=True)

    async def get_finding(self, ctx: TenantContext, finding_id: UUID) -> Finding:
        return self._get(self._findings, ctx, finding_id)

    async def save_finding(
        self, ctx: TenantContext, f: Finding, now: datetime, *, expected: int | None = None
    ) -> Finding:
        check_finding(f)
        old = self._findings.get((ctx.user_id, f.id))
        return self._save(
            self._findings,
            ctx,
            replace(f, title=f.title.strip()),
            now,
            expected,
            {
                "created_at": old.created_at if old else now,
                "created_by": old.created_by if old else f.created_by,
            },
        )

    def _delete[T: Finding | Claim](
        self, table: _Rows[T], ctx: TenantContext, key: UUID, expected: int
    ) -> None:
        row = self._get(table, ctx, key)
        if row.version != expected:
            raise FindingConflict(row.version)
        del table[(ctx.user_id, key)]

    async def delete_finding(self, ctx: TenantContext, finding_id: UUID, expected: int) -> None:
        self._delete(self._findings, ctx, finding_id, expected)

    async def delete_claim(self, ctx: TenantContext, claim_id: UUID, expected: int) -> None:
        self._delete(self._claims, ctx, claim_id, expected)

    async def claims(self, ctx: TenantContext, scope_id: str | None = None) -> list[Claim]:
        return sorted(
            (
                c
                for c in self._list(self._claims, ctx)
                if scope_id is None or c.scope_id == scope_id
            ),
            key=lambda c: (c.code, c.id),
        )

    async def get_claim(self, ctx: TenantContext, claim_id: UUID) -> Claim:
        return self._get(self._claims, ctx, claim_id)

    async def save_claim(
        self, ctx: TenantContext, c: Claim, now: datetime, *, expected: int | None = None
    ) -> Claim:
        check_claim(c)
        if expected is None:
            try:
                paper = UUID(c.paper_id.strip())
            except ValueError:
                paper = None
            if (
                paper is not None
                and (ctx.user_id, c.scope_id, c.paper_kind, paper) not in self.papers
            ):
                raise FindingNotFound
        old = self._claims.get((ctx.user_id, c.id))
        fixed = {"paper_kind": old.paper_kind, "paper_id": old.paper_id} if old else {}
        return self._save(self._claims, ctx, c, now, expected, fixed)

    async def baselines(self, ctx: TenantContext, scope_id: str | None = None) -> list[Baseline]:
        return sorted(
            (
                b
                for b in self._list(self._baselines, ctx)
                if scope_id is None or b.scope_id == scope_id
            ),
            key=lambda b: (b.code, b.id),
        )

    async def get_baseline(self, ctx: TenantContext, baseline_id: UUID) -> Baseline:
        return self._get(self._baselines, ctx, baseline_id)

    async def save_baseline(
        self, ctx: TenantContext, b: Baseline, now: datetime, *, expected: int | None = None
    ) -> Baseline:
        check_baseline(b)
        if b.run_id is not None and (ctx.user_id, b.run_id) not in self.experiments:
            raise FindingNotFound
        if b.test_eval_id is not None:
            ev = await self.get_test_eval(ctx, b.test_eval_id)
            if (
                ev.run_id != b.run_id
                or ev.state != "done"
                or ev.superseded_by is not None
                or ev.decided_at is None
                or ev.executed_at is None
                or ev.metrics != b.metrics
            ):
                raise FindingNotFound
        old = self._baselines.get((ctx.user_id, b.id))
        return self._save(
            self._baselines,
            ctx,
            replace(b, method=b.method.strip()),
            now,
            expected,
            {"registered_by": old.registered_by} if old else {},
        )

    async def test_evals(
        self, ctx: TenantContext, variant_id: UUID | None = None
    ) -> list[TestEval]:
        rows = [
            e
            for e in self._list(self._evals, ctx)
            if variant_id is None or e.variant_id == variant_id
        ]
        rows.sort(key=lambda e: e.id)
        return sorted(rows, key=lambda e: e.created_at or datetime.min, reverse=True)

    async def get_test_eval(self, ctx: TenantContext, eval_id: UUID) -> TestEval:
        return self._get(self._evals, ctx, eval_id)

    async def request_test_eval(
        self, ctx: TenantContext, e: TestEval, now: datetime, *, supersede: UUID | None = None
    ) -> TestEval:
        if (ctx.user_id, e.variant_id) not in self.variants or (
            ctx.user_id,
            e.run_id,
        ) not in self.experiments:
            raise FindingNotFound
        if (ctx.user_id, e.id) in self._evals:
            raise FindingConflict(0, "test_eval_exists")
        live = [
            x
            for x in self._list(self._evals, ctx)
            if x.variant_id == e.variant_id and x.superseded_by is None and x.state != "rejected"
        ]
        if live:
            if supersede is None or live[0].id != supersede:
                raise FindingConflict(0, "test_eval_exists")
            old = live[0]
            self._evals[(ctx.user_id, old.id)] = replace(
                old, superseded_by=e.id, version=old.version + 1
            )
        saved = replace(e, state="requested", metrics={}, version=1, created_at=now)
        self._evals[(ctx.user_id, e.id)] = saved
        return saved

    async def save_test_eval(self, ctx: TenantContext, e: TestEval, *, expected: int) -> TestEval:
        old = self._get(self._evals, ctx, e.id)
        if old.version != expected:
            raise FindingConflict(old.version)
        saved = replace(
            old,
            state=e.state,
            split_hash=e.split_hash,
            metrics=e.metrics,
            decided_at=e.decided_at,
            executed_by=e.executed_by,
            executed_at=e.executed_at,
            version=old.version + 1,
        )
        self._evals[(ctx.user_id, e.id)] = saved
        return saved
