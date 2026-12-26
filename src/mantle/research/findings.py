"""Findings, claim checks, baselines and the test-set lock (m32 §4.3, §4.8; R-07, R-03).

- A bot's finding must cite at least one variant or run as evidence (``evidence`` links).
- Reproduced baselines read their numbers from stored run metrics (at the rule's step) or from a
  completed test evaluation; the request's own numbers are ignored.
- A test evaluation is requested (by the user or a bot), approved or rejected only by the user,
  and its result is written once by the SDK.
"""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.experiments_protocol import ExperimentStore
from mantle.substrate.research_citations_protocol import marks_in
from mantle.substrate.research_findings_protocol import (
    Baseline,
    BaselineSource,
    CheckpointRule,
    Claim,
    ClaimStatus,
    Finding,
    FindingConflict,
    FindingKind,
    FindingNotFound,
    FindingStatus,
    FindingStore,
    InvalidFinding,
    TestEval,
)
from mantle.substrate.research_protocol import CounterKind, check_scope
from mantle.substrate.research_runs_protocol import RunInfoStore, RunNotFound

from .archive import Archive

EVIDENCE_KINDS = ("variant", "run")


class Findings:
    def __init__(
        self,
        store: FindingStore,
        archive: Archive,
        runs: RunInfoStore,
        experiments: ExperimentStore,
        ids: Callable[[], UUID],
        now: Callable[[], datetime],
    ) -> None:
        self.store, self.archive, self.runs, self.experiments = store, archive, runs, experiments
        self._ids, self._now = ids, now

    def new_id(self) -> UUID:
        return self._ids()

    def now(self) -> datetime:
        return self._now()

    async def _code(self, ctx: TenantContext, scope_id: str, kind: CounterKind) -> str:
        number = await self.archive.store.next_code(ctx, scope_id, kind)
        return f"{kind}-{number:02d}"

    async def _variant_scope(self, ctx: TenantContext, variant_id: UUID) -> str:
        variant = await self.archive.store.get_variant(ctx, variant_id)
        return (await self.archive.store.get_idea(ctx, variant.idea_id)).scope_id

    async def _check_run(
        self,
        ctx: TenantContext,
        scope_id: str,
        run_id: UUID,
        *,
        evaluation_variant: UUID | None = None,
    ) -> None:
        """Never use one project's run as another project's evidence."""
        try:
            run = await self.runs.get(ctx, run_id)
        except RunNotFound:
            # Older evaluations predate research_runs. Their variant supplies the scope.
            # The repository also requires an existing experiment for this owner.
            if evaluation_variant is None:
                raise FindingNotFound from None
            experiment = await self.experiments.get(ctx, run_id)
            if experiment is not None and experiment.project != scope_id.rsplit("/project:", 1)[-1]:
                raise FindingNotFound from None
            return
        if run.variant_id is None or (
            evaluation_variant is not None and run.variant_id != evaluation_variant
        ):
            raise FindingNotFound
        if await self._variant_scope(ctx, run.variant_id) != scope_id:
            raise FindingNotFound

    async def add_finding(
        self,
        ctx: TenantContext,
        scope_id: str,
        kind: FindingKind,
        title: str,
        body: str = "",
        *,
        evidence: list[tuple[str, UUID]] | None = None,
        created_by: JsonObject | None = None,
        source_status: FindingStatus = "open",
    ) -> Finding:
        check_scope(ctx, scope_id)
        evidence = evidence or []
        if any(k not in EVIDENCE_KINDS for k, _ in evidence) or len(evidence) > 20:
            raise InvalidFinding("evidence")
        by = created_by or {"kind": "user"}
        # A phenomenon or problem comes before any experiment; it says where it was seen (0023 §4).
        seen = kind in ("phenomenon", "problem") and marks_in(body)
        if by.get("kind") == "bot" and not evidence and not seen:
            raise InvalidFinding("evidence")
        for k, target in evidence:
            if k == "variant":
                if await self._variant_scope(ctx, target) != scope_id:
                    raise FindingNotFound
            else:
                await self._check_run(ctx, scope_id, target)
        finding = await self.store.save_finding(
            ctx,
            Finding(
                self._ids(),
                scope_id,
                await self._code(ctx, scope_id, "F"),
                kind,
                title,
                body,
                source_status,
                by,
            ),
            self._now(),
        )
        for k, target in evidence:
            await self.archive.link(
                ctx,
                "finding",
                finding.id,
                k,
                "evidence",
                dst_id=target,
                origin="field",
                created_by=by,
            )
        await self.archive.sync_mentions(ctx, "finding", finding.id, scope_id, body)
        return finding

    async def update_finding(self, ctx: TenantContext, finding: Finding, expected: int) -> Finding:
        saved = await self.store.save_finding(ctx, finding, self._now(), expected=expected)
        await self.archive.sync_mentions(ctx, "finding", saved.id, saved.scope_id, saved.body)
        return saved

    async def idea_from_finding(
        self, ctx: TenantContext, finding_id: UUID, slug: str, title: str
    ) -> Any:
        finding = await self.store.get_finding(ctx, finding_id)
        return await self.archive.create_idea(
            ctx,
            finding.scope_id,
            slug,
            title,
            origin=f"来自 [[{finding.code}]]：{finding.title}",
            source=("finding", finding.id),
        )

    async def add_claim(
        self,
        ctx: TenantContext,
        scope_id: str,
        paper_kind: str,
        paper_id: str,
        statement: str,
        anchor: str = "",
    ) -> Claim:
        check_scope(ctx, scope_id)
        if paper_kind not in ("record", "library"):
            raise InvalidFinding("paper_kind")
        return await self.store.save_claim(
            ctx,
            Claim(
                self._ids(),
                scope_id,
                await self._code(ctx, scope_id, "C"),
                "record" if paper_kind == "record" else "library",
                paper_id,
                anchor,
                statement,
            ),
            self._now(),
        )

    async def check_claim(
        self, ctx: TenantContext, claim_id: UUID, status: ClaimStatus, note: str, expected: int
    ) -> Claim:
        claim = await self.store.get_claim(ctx, claim_id)
        return await self.store.save_claim(
            ctx, replace(claim, status=status, note=note), self._now(), expected=expected
        )

    async def _run_metrics(
        self,
        ctx: TenantContext,
        run_id: UUID,
        rule: CheckpointRule,
        step: int | None,
        names: list[str],
    ) -> tuple[JsonObject, int | None]:
        if await self.experiments.get(ctx, run_id) is None:
            raise FindingNotFound
        keys = {k.key: k for k in await self.experiments.keys(ctx, run_id)}
        wanted = [n for n in names if n in keys] or list(keys)[:20]
        if rule == "best_val":
            try:
                info = await self.runs.get(ctx, run_id)
            except RunNotFound:
                info = None
            points = info.snapshot.get("checkpoints", []) if info else []
            if not isinstance(points, list):
                raise InvalidFinding("checkpoint_rule")
            best_step = next(
                (
                    p.get("step")
                    for p in reversed(points)
                    if isinstance(p, dict) and p.get("kind") == "best_val"
                ),
                None,
            )
            if not isinstance(best_step, int):
                raise InvalidFinding("checkpoint_rule")
            step = best_step
            rule = "step"
        if rule in ("final", "last"):
            return {n: keys[n].last_value for n in wanted}, None
        if step is None:
            raise InvalidFinding("step")
        series = await self.experiments.series(ctx, run_id, wanted, 1_000_000)
        values: dict[str, Any] = {}
        for name, points_ in series.items():
            hit = next((p for p in points_ if p.step == step), None)
            if hit is not None:
                values[name] = hit.value
        if not values:
            raise InvalidFinding("step")
        return values, step

    async def register_baseline(
        self,
        ctx: TenantContext,
        scope_id: str,
        method: str,
        source: BaselineSource,
        *,
        split: str = "",
        eval_set: str = "val",
        checkpoint_rule: CheckpointRule = "final",
        step: int | None = None,
        metrics: JsonObject | None = None,
        citation: str = "",
        run_id: UUID | None = None,
        test_eval_id: UUID | None = None,
        registered_by: JsonObject | None = None,
    ) -> Baseline:
        check_scope(ctx, scope_id)
        if eval_set not in ("val", "test"):
            raise InvalidFinding("eval_set")
        values: JsonObject = dict(metrics or {})
        if source == "reported" and (run_id is not None or test_eval_id is not None):
            raise InvalidFinding("source")
        if source == "reproduced":
            if eval_set == "test":
                if test_eval_id is None:
                    raise InvalidFinding("test_eval_id")
                evaluation = await self.store.get_test_eval(ctx, test_eval_id)
                if await self._variant_scope(
                    ctx, evaluation.variant_id
                ) != scope_id or run_id not in (None, evaluation.run_id):
                    raise FindingNotFound
                await self._check_run(
                    ctx, scope_id, evaluation.run_id, evaluation_variant=evaluation.variant_id
                )
                if (
                    evaluation.state != "done"
                    or evaluation.superseded_by is not None
                    or evaluation.decided_at is None
                    or evaluation.executed_at is None
                ):
                    raise InvalidFinding("test_eval_id")
                values, run_id = dict(evaluation.metrics), evaluation.run_id
            else:
                if run_id is None:
                    raise InvalidFinding("run_id")
                if test_eval_id is not None:
                    raise InvalidFinding("test_eval_id")
                await self._check_run(ctx, scope_id, run_id)
                values, picked = await self._run_metrics(
                    ctx, run_id, checkpoint_rule, step, list(values)
                )
                step = picked if picked is not None else step
        baseline = await self.store.save_baseline(
            ctx,
            Baseline(
                self._ids(),
                scope_id,
                await self._code(ctx, scope_id, "B"),
                method,
                source,
                split,
                eval_set,  # type: ignore[arg-type]
                checkpoint_rule,
                step,
                values,
                citation,
                run_id,
                test_eval_id,
                registered_by or {"kind": "user"},
            ),
            self._now(),
        )
        if run_id is not None:
            await self.archive.link(
                ctx, "baseline", baseline.id, "run", "baseline_of", dst_id=run_id, origin="field"
            )
        return baseline

    async def request_test_eval(
        self,
        ctx: TenantContext,
        variant_id: UUID,
        run_id: UUID,
        checkpoint: JsonObject,
        *,
        requested_by: JsonObject | None = None,
        supersede_reason: str = "",
    ) -> TestEval:
        scope = await self._variant_scope(ctx, variant_id)
        await self._check_run(ctx, scope, run_id, evaluation_variant=variant_id)
        if checkpoint.get("rule") not in ("best_val", "last", "step_n") or not isinstance(
            checkpoint.get("path", ""), str
        ):
            raise InvalidFinding("checkpoint")
        live = [
            e
            for e in await self.store.test_evals(ctx, variant_id)
            if e.superseded_by is None and e.state != "rejected"
        ]
        supersede = None
        if live:
            if not supersede_reason.strip():
                raise FindingConflict(live[0].version, "test_eval_exists")
            supersede = live[0].id
        if len(supersede_reason) > 1000:
            raise InvalidFinding("supersede_reason")
        return await self.store.request_test_eval(
            ctx,
            TestEval(
                self._ids(),
                variant_id,
                run_id,
                {k: checkpoint[k] for k in ("path", "step", "rule") if k in checkpoint},
                requested_by=requested_by or {"kind": "user"},
                supersede_reason=supersede_reason,
            ),
            self._now(),
            supersede=supersede,
        )

    async def decide_test_eval(
        self, ctx: TenantContext, eval_id: UUID, approve: bool, expected: int
    ) -> TestEval:
        evaluation = await self.store.get_test_eval(ctx, eval_id)
        if evaluation.state != "requested" or evaluation.superseded_by is not None:
            raise FindingConflict(evaluation.version, "state_conflict")
        return await self.store.save_test_eval(
            ctx,
            replace(
                evaluation, state="approved" if approve else "rejected", decided_at=self._now()
            ),
            expected=expected,
        )

    async def test_eval_result(
        self,
        ctx: TenantContext,
        eval_id: UUID,
        metrics: JsonObject,
        split_hash: str,
        executed_by: JsonObject,
    ) -> TestEval:
        evaluation = await self.store.get_test_eval(ctx, eval_id)
        if (
            evaluation.state != "approved"
            or evaluation.executed_at is not None
            or evaluation.superseded_by is not None
        ):
            raise FindingConflict(evaluation.version, "state_conflict")
        if (
            not metrics
            or len(metrics) > 50
            or any(not isinstance(v, int | float) or isinstance(v, bool) for v in metrics.values())
        ):
            raise InvalidFinding("metrics")
        return await self.store.save_test_eval(
            ctx,
            replace(
                evaluation,
                state="done",
                metrics=dict(metrics),
                split_hash=split_hash[:100],
                executed_by={k: executed_by[k] for k in ("kind", "id", "via") if k in executed_by},
                executed_at=self._now(),
            ),
            expected=evaluation.version,
        )

    async def parent_value(
        self, ctx: TenantContext, variant_id: UUID, metric: str, step: int
    ) -> float | None:
        """The metric at ``step`` in the parent variant's latest valid finished run (for ``expect``)."""
        variant = await self.archive.store.get_variant(ctx, variant_id)
        if variant.parent_id is None:
            return None
        for info in await self.runs.for_variant(ctx, variant.parent_id):
            if info.outcome == "invalid" or info.end_reason != "finished":
                continue
            series = await self.experiments.series(ctx, info.experiment_id, [metric], 1_000_000)
            hit = next((p for p in series.get(metric, []) if p.step == step), None)
            if hit is not None:
                return hit.value
        return None
