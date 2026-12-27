"""Owner-reviewed research suggestions. Acceptance saves a draft, never a job."""

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork
from .research_protocol import InvalidResearch, check_scope

type CandidateStatus = Literal["pending", "accepted", "rejected"]
type CandidateDecision = Literal["accepted", "rejected"]

WRITE_TOOLS = frozenset(
    {
        "research.idea.create",
        "research.idea.update",
        "research.variant.derive",
        "research.variant.update",
        "research.finding.add",
        "research.finding.update",
        "research.claim.update",
        "research.queue.submit",
        "research.queue.reorder",
        "research.run.stop",
        "research.baseline.register",
        "research.test_eval.request",
        "research.board.design",
        "research.snapshot.create",
        "research.doc.draft",
    }
)
_PRIVATE_KEY = re.compile(
    r"(?:command|cmd|shell|argv|workdir|env|environment|password|passwd|secret|credentials?|"
    r"cookie|api[_-]?key|authorization|access[_-]?token|refresh[_-]?token|token|private[_-]?key)",
    re.IGNORECASE,
)


class CandidateNotFound(LookupError):
    pass


class CandidateConflict(ValueError):
    pass


class InvalidCandidate(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Candidate:
    id: UUID
    scope_id: str
    bot_id: UUID
    run_id: UUID
    tool: str
    proposal: JsonObject = field(repr=False)
    created_at: datetime
    status: CandidateStatus = "pending"
    version: int = 1
    decided_at: datetime | None = None
    auto: bool = False
    """It counted without the owner looking (0026)."""


def _check_value(value: object, depth: int = 0) -> None:
    if depth > 16:
        raise InvalidCandidate("proposal")
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str) or _PRIVATE_KEY.fullmatch(key) or "\0" in key:
                raise InvalidCandidate("proposal")
            _check_value(child, depth + 1)
    elif isinstance(value, list):
        for child in value:
            _check_value(child, depth + 1)
    elif isinstance(value, str):
        if "\0" in value:
            raise InvalidCandidate("proposal")
    elif value is not None and not isinstance(value, (bool, int, float)):
        raise InvalidCandidate("proposal")


def check_candidate(ctx: TenantContext, draft: Candidate) -> None:
    try:
        check_scope(ctx, draft.scope_id)
    except InvalidResearch:
        raise CandidateNotFound from None
    if (
        draft.tool not in WRITE_TOOLS
        or draft.status != "pending"
        or draft.version != 1
        or draft.decided_at is not None
        or not isinstance(draft.proposal, dict)
        or not draft.proposal
    ):
        raise InvalidCandidate("candidate")
    _check_value(draft.proposal)
    try:
        size = len(json.dumps(draft.proposal, allow_nan=False, ensure_ascii=False).encode())
    except (ValueError, TypeError):
        raise InvalidCandidate("proposal") from None
    if size > 65_536:
        raise InvalidCandidate("proposal")


class CandidateStore(Protocol):
    async def propose(
        self,
        ctx: TenantContext,
        draft: Candidate,
        *,
        lease_epoch: int,
        bot_version: int,
        work: UnitOfWork | None = None,
    ) -> Candidate: ...
    async def candidates(
        self, ctx: TenantContext, scope_id: str, status: CandidateStatus | None = None
    ) -> list[Candidate]: ...
    async def get(self, ctx: TenantContext, scope_id: str, candidate_id: UUID) -> Candidate: ...
    async def decide(
        self,
        ctx: TenantContext,
        scope_id: str,
        candidate_id: UUID,
        status: CandidateDecision,
        expected: int,
        now: datetime,
        *,
        auto: bool = False,
        work: UnitOfWork | None = None,
    ) -> Candidate: ...
