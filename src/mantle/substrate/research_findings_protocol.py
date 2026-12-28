"""Findings, paper-claim checks, baselines and test-set evaluations (m32 §2.2, §2.4; R-07, R-03).

Codes (``F-01``, ``C-01``, ``B-01``) come from the project counters. Reproduced baselines take
their numbers from a run's metrics at a step or from a completed test evaluation, never from
the user. A variant has at most one live test evaluation; replacing it needs a reason.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

type FindingKind = Literal["phenomenon", "result", "problem", "conclusion"]
type FindingStatus = Literal["open", "verified", "resolved", "rejected"]
type ClaimStatus = Literal["unverified", "consistent", "partial", "inconsistent"]
type BaselineSource = Literal["reported", "reproduced"]
type CheckpointRule = Literal["final", "best_val", "last", "step"]
type EvalState = Literal["requested", "approved", "rejected", "done"]

MAX_METRICS = 200
"""Of one baseline or test evaluation: a full evaluation logs more than fifty."""


class FindingNotFound(LookupError):
    pass


class FindingConflict(ValueError):
    def __init__(self, current: int, reason: str = "version_conflict") -> None:
        super().__init__(reason)
        self.current = current
        self.reason = reason


class InvalidFinding(ValueError):
    """The message names the field."""


@dataclass(frozen=True, slots=True)
class Finding:
    id: UUID
    scope_id: str
    code: str
    kind: FindingKind
    title: str
    body: str = ""
    status: FindingStatus = "open"
    created_by: JsonObject = field(default_factory=dict)
    version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Claim:
    id: UUID
    scope_id: str
    code: str
    paper_kind: Literal["record", "library"]
    paper_id: str
    anchor: str
    statement: str
    status: ClaimStatus = "unverified"
    note: str = ""
    version: int = 1
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Baseline:
    id: UUID
    scope_id: str
    code: str
    method: str
    source: BaselineSource
    split: str
    eval_set: Literal["val", "test"]
    checkpoint_rule: CheckpointRule = "final"
    step: int | None = None
    metrics: JsonObject = field(default_factory=dict)
    citation: str = ""
    run_id: UUID | None = None
    test_eval_id: UUID | None = None
    registered_by: JsonObject = field(default_factory=dict)
    version: int = 1
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class TestEval:
    id: UUID
    variant_id: UUID
    run_id: UUID
    checkpoint: JsonObject
    state: EvalState = "requested"
    split_hash: str = ""
    metrics: JsonObject = field(default_factory=dict)
    requested_by: JsonObject = field(default_factory=dict)
    decided_at: datetime | None = None
    executed_by: JsonObject = field(default_factory=dict)
    executed_at: datetime | None = None
    superseded_by: UUID | None = None
    supersede_reason: str = ""
    version: int = 1
    created_at: datetime | None = None


def check_finding(f: Finding) -> None:
    if f.kind not in ("phenomenon", "result", "problem", "conclusion"):
        raise InvalidFinding("kind")
    if not f.title.strip() or len(f.title) > 200 or len(f.body) > 20000:
        raise InvalidFinding("title")


def check_claim(c: Claim) -> None:
    if not c.statement.strip() or len(c.statement) > 1000 or len(c.note) > 4000:
        raise InvalidFinding("statement")
    if not 0 < len(c.paper_id) <= 200 or len(c.anchor) > 200:
        raise InvalidFinding("paper_id")


def check_baseline(b: Baseline) -> None:
    if not b.method.strip() or len(b.method) > 120 or len(b.split) > 120:
        raise InvalidFinding("method")
    if b.source == "reported" and not b.citation.strip():
        raise InvalidFinding("citation")
    if len(b.citation) > 500:
        raise InvalidFinding("citation")
    if b.source == "reproduced":
        if b.eval_set == "test" and b.test_eval_id is None:
            raise InvalidFinding("test_eval_id")
        if b.eval_set == "val" and b.run_id is None:
            raise InvalidFinding("run_id")
    if b.checkpoint_rule == "step" and b.step is None:
        raise InvalidFinding("step")
    if len(b.metrics) > MAX_METRICS or any(
        not isinstance(v, int | float) or isinstance(v, bool) for v in b.metrics.values()
    ):
        raise InvalidFinding("metrics")


class FindingStore(Protocol):
    async def findings(self, ctx: TenantContext, scope_id: str | None = None) -> list[Finding]: ...

    async def get_finding(self, ctx: TenantContext, finding_id: UUID) -> Finding: ...

    async def save_finding(
        self, ctx: TenantContext, f: Finding, now: datetime, *, expected: int | None = None
    ) -> Finding: ...

    async def delete_finding(self, ctx: TenantContext, finding_id: UUID, expected: int) -> None:
        """With every link to it."""
        ...

    async def claims(self, ctx: TenantContext, scope_id: str | None = None) -> list[Claim]: ...

    async def get_claim(self, ctx: TenantContext, claim_id: UUID) -> Claim: ...

    async def save_claim(
        self, ctx: TenantContext, c: Claim, now: datetime, *, expected: int | None = None
    ) -> Claim: ...

    async def delete_claim(self, ctx: TenantContext, claim_id: UUID, expected: int) -> None: ...

    async def baselines(
        self, ctx: TenantContext, scope_id: str | None = None
    ) -> list[Baseline]: ...

    async def get_baseline(self, ctx: TenantContext, baseline_id: UUID) -> Baseline: ...

    async def save_baseline(
        self, ctx: TenantContext, b: Baseline, now: datetime, *, expected: int | None = None
    ) -> Baseline: ...

    async def test_evals(
        self, ctx: TenantContext, variant_id: UUID | None = None
    ) -> list[TestEval]: ...

    async def get_test_eval(self, ctx: TenantContext, eval_id: UUID) -> TestEval: ...

    async def request_test_eval(
        self, ctx: TenantContext, e: TestEval, now: datetime, *, supersede: UUID | None = None
    ) -> TestEval:
        """Insert; with ``supersede`` the live one is marked replaced in the same transaction.

        A second live evaluation for the variant raises ``FindingConflict(reason="test_eval_exists")``.
        """
        ...

    async def save_test_eval(
        self, ctx: TenantContext, e: TestEval, *, expected: int
    ) -> TestEval: ...
