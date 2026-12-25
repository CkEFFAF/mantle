"""Review project suggestions without dispatching tools or mutating research objects."""

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from mantle.core.principal import Principal, PrincipalKind
from mantle.core.protocol import Clock, JsonObject
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.research_candidates_protocol import (
    Candidate,
    CandidateDecision,
    CandidateNotFound,
    CandidateStatus,
    CandidateStore,
    InvalidCandidate,
)
from mantle.substrate.research_protocol import InvalidResearch, check_scope


@dataclass(frozen=True, slots=True)
class Summary:
    id: UUID
    scope_id: str
    bot_id: UUID
    run_id: UUID
    tool: str
    created_at: datetime
    status: CandidateStatus
    version: int
    decided_at: datetime | None
    target: str
    """What it is about, as ``kind:id``, or ``kind:new`` for something that does not exist yet."""


@dataclass(frozen=True, slots=True)
class Detail(Summary):
    proposal: JsonObject = field(repr=False)


_CHANGES = ("idea", "variant", "finding", "claim", "board")


def target_of(row: Candidate) -> str:
    """Which page shows it. A new variant belongs to its idea."""
    kind = row.tool.split(".")[1]
    if row.tool == "research.variant.derive":
        kind = "idea"
    if kind == "doc":
        return f"doc:{row.proposal.get('updates') or 'new'}"
    if kind not in _CHANGES:
        return kind
    return f"{kind}:{row.proposal.get(kind + '_id') or 'new'}"


def _summary(row: Candidate, scope: str, *, include_proposal: bool = False) -> Summary:
    if row.scope_id != scope:
        raise CandidateNotFound
    fields = (
        row.id,
        row.scope_id,
        row.bot_id,
        row.run_id,
        row.tool,
        row.created_at,
        row.status,
        row.version,
        row.decided_at,
        target_of(row),
    )
    if include_proposal:
        return Detail(*fields, row.proposal)
    return Summary(*fields)


def _project(principal: Principal, scope: str) -> None:
    if scope.partition("/")[0] != f"user:{principal.user_id}":
        raise CandidateNotFound
    try:
        check_scope(principal.tenant(), scope)
    except InvalidResearch:
        raise InvalidCandidate("scope") from None
    if not scope.rsplit("/", 1)[-1].startswith("project:") or scope.count("/project:") != 1:
        raise InvalidCandidate("scope")


def _browser(principal: Principal) -> bool:
    return principal.kind is PrincipalKind.SESSION and principal.session_id is not None


@dataclass(frozen=True, slots=True)
class Review:
    store: CandidateStore
    clock: Clock

    async def candidates(
        self, principal: Principal, scope: str, status: CandidateStatus | None = None
    ) -> list[Summary]:
        _project(principal, scope)
        rows = await self.store.candidates(principal.tenant(), scope, status)
        return [_summary(row, scope) for row in rows]

    async def get(self, principal: Principal, scope: str, candidate_id: UUID) -> Summary:
        _project(principal, scope)
        row = await self.store.get(principal.tenant(), scope, candidate_id)
        return _summary(row, scope, include_proposal=_browser(principal))

    async def decide(
        self,
        principal: Principal,
        scope: str,
        candidate_id: UUID,
        status: CandidateDecision,
        version: int,
        *,
        work: UnitOfWork | None = None,
    ) -> Summary:
        """An accepted proposal stays in the candidate store as an owner draft."""
        if not _browser(principal):
            raise CandidateNotFound
        _project(principal, scope)
        if (
            status not in ("accepted", "rejected")
            or type(version) is not int
            or not 1 <= version <= 2147483647
        ):
            raise InvalidCandidate("decision")
        row = await self.store.decide(
            principal.tenant(), scope, candidate_id, status, version, self.clock.now(), work=work
        )
        return _summary(row, scope)
