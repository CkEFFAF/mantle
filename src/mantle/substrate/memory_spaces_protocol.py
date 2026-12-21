"""W-07. Commands contain publishable text only. Recheck identity and policy on commit."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .groups_protocol import GroupRole
from .memory_protocol import MemoryKind, MemoryTier, Sensitivity

type Submit = Literal["direct", "self_confirm", "admin_approval"]
type ProposalState = Literal["pending", "approved", "rejected", "withdrawn", "expired"]
type Decision = Literal["approve", "reject", "withdraw"]
type ReaderPolicy = Literal["members_bots", "members_only"]


@dataclass(frozen=True, slots=True)
class SpaceRules:
    submit: Submit = "admin_approval"
    admin_kinds: tuple[MemoryKind, ...] = ("decision",)
    forbidden_sensitivity: tuple[Sensitivity, ...] = ("sensitive",)
    redact: bool = True
    reader_policy: ReaderPolicy = "members_only"
    version: int = 0

    def approval(self, kind: MemoryKind) -> Submit:
        return "admin_approval" if kind in self.admin_kinds else self.submit


@dataclass(frozen=True, slots=True)
class Space:
    group_id: UUID
    name: str
    role: GroupRole
    rules: SpaceRules
    memory_count: int
    pending_count: int


@dataclass(frozen=True, slots=True)
class Submission:
    group_id: UUID
    text: str
    kind: MemoryKind
    sensitivity: Sensitivity
    tier: MemoryTier
    rules_version: int
    redacted: bool = True
    source_memory_id: UUID | None = None
    source_version: int | None = None
    bot_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class Proposal:
    id: UUID
    group_id: UUID
    user_id: UUID
    bot_id: UUID | None
    text: str
    kind: MemoryKind
    state: ProposalState
    approval: Submit
    created_at: datetime
    source_memory_id: UUID | None = None
    result_memory_id: UUID | None = None
    decided_by: UUID | None = None
    decided_at: datetime | None = None
    reason: str | None = None


class MemorySpaceStore(Protocol):
    async def spaces(self, ctx: TenantContext, now: datetime) -> list[Space]: ...
    async def rules(self, ctx: TenantContext, group_id: UUID) -> SpaceRules: ...
    async def put_rules(
        self, ctx: TenantContext, group_id: UUID, rules: SpaceRules, now: datetime
    ) -> SpaceRules: ...
    async def submit(self, ctx: TenantContext, draft: Submission, now: datetime) -> Proposal: ...
    async def proposals(
        self, ctx: TenantContext, group_id: UUID, state: ProposalState | None, now: datetime
    ) -> list[Proposal]: ...
    async def decide(
        self,
        ctx: TenantContext,
        proposal_id: UUID,
        decision: Decision,
        reason: str | None,
        now: datetime,
    ) -> Proposal: ...
