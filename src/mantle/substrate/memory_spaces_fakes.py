"""In-memory shared-space rules, proposals, and atomic publication."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import UUID

from mantle.core.protocol import IdSource
from mantle.core.sensitivity import classify
from mantle.core.tenancy import TenantContext
from mantle.core.trust import origin

from .events_fakes import InMemoryEventLog
from .groups_protocol import WRITE_ROLES, Group, GroupStore
from .memory_fakes import InMemoryMemoryStore
from .memory_protocol import (
    MEMORY_KINDS,
    InvalidMemory,
    MemoryConflict,
    MemoryDraft,
    MemoryForbidden,
    MemoryNotFound,
    Readers,
)
from .memory_spaces_protocol import (
    Decision,
    Proposal,
    ProposalState,
    Space,
    SpaceRules,
    Submission,
)
from .protocol import Owner, UnitOfWork

_LIFETIME = timedelta(days=30)


@dataclass(frozen=True, slots=True)
class _Entry:
    draft: Submission
    proposal: Proposal


class InMemoryMemorySpaceStore:
    def __init__(
        self,
        groups: GroupStore,
        memory: InMemoryMemoryStore,
        events: InMemoryEventLog,
        ids: IdSource,
    ) -> None:
        self._groups = groups
        self._memory = memory
        self._events = events
        self._ids = ids
        self._rules: dict[UUID, SpaceRules] = {}
        self._proposals: dict[UUID, _Entry] = {}

    async def _group(self, ctx: TenantContext, group_id: UUID) -> Group:
        group = await self._groups.get(ctx, group_id)
        if group is None:
            raise MemoryNotFound
        return group

    @staticmethod
    def _require_writer(ctx: TenantContext, group: Group) -> None:
        if group.role not in WRITE_ROLES or group.id not in ctx.group_write_ids:
            raise MemoryForbidden

    @staticmethod
    def _at(proposal: Proposal, members: dict[UUID, datetime], now: datetime) -> Proposal:
        if proposal.state != "pending":
            return proposal
        joined_at = members.get(proposal.user_id)
        if joined_at is None or joined_at > proposal.created_at:
            return replace(proposal, state="withdrawn")
        if proposal.created_at + _LIFETIME <= now:
            return replace(proposal, state="expired")
        return proposal

    async def _joined(self, ctx: TenantContext, group: Group) -> dict[UUID, datetime]:
        return {
            member.user_id: member.created_at
            for member in await self._groups.list_members(ctx, group.id)
        }

    @staticmethod
    def _view(ctx: TenantContext, proposal: Proposal) -> Proposal:
        if ctx.user_id != proposal.user_id:
            return replace(proposal, source_memory_id=None)
        return proposal

    @staticmethod
    def _visible(ctx: TenantContext, group: Group, proposal: Proposal) -> bool:
        return proposal.group_id == group.id and (
            group.role == "owner" or ctx.user_id == proposal.user_id
        )

    async def spaces(self, ctx: TenantContext, now: datetime) -> list[Space]:
        spaces = []
        for group in await self._groups.list_groups(ctx):
            members = await self._joined(ctx, group)
            space = Space(
                group.id,
                group.name,
                group.role,
                self._rules.get(group.id, SpaceRules()),
                sum(
                    item.owner == Owner.group(group.id)
                    and item.scope_id == f"group:{group.id}"
                    and item.status == "active"
                    and (item.valid_until is None or item.valid_until > now)
                    for item in self._memory._items.values()
                ),
                sum(
                    self._visible(ctx, group, row.proposal)
                    and self._at(row.proposal, members, now).state == "pending"
                    for row in self._proposals.values()
                ),
            )
            spaces.append(space)
        return spaces

    async def rules(self, ctx: TenantContext, group_id: UUID) -> SpaceRules:
        await self._group(ctx, group_id)
        return self._rules.get(group_id, SpaceRules())

    async def put_rules(
        self, ctx: TenantContext, group_id: UUID, rules: SpaceRules, now: datetime
    ) -> SpaceRules:
        async with self._events.unit_of_work(ctx) as work:
            group = await self._group(ctx, group_id)
            self._require_writer(ctx, group)
            if group.role != "owner":
                raise MemoryForbidden
            current = self._rules.get(group_id, SpaceRules())
            self._check_version(rules.version, current.version)
            changed = replace(rules, version=current.version + 1)
            if changed.reader_policy != current.reader_policy:
                readers = Readers("none") if changed.reader_policy == "members_only" else None
                for row in self._proposals.values():
                    if row.proposal.group_id == group_id and row.proposal.result_memory_id:
                        item = self._memory._items.get(row.proposal.result_memory_id)
                        if item is not None and item.status != "deleted":
                            self._memory._replace(work, item, replace(item, readers=readers), now)
            self._rules[group_id] = changed
            return changed

    @staticmethod
    def _check_version(used: int, current: int) -> None:
        if used != current:
            raise MemoryConflict(current)

    def _check_source(self, user_id: UUID, draft: Submission, now: datetime) -> None:
        if draft.source_memory_id is None:
            if draft.source_version is not None or not draft.redacted:
                raise InvalidMemory
            return
        # Simulate the private, owner-checked source lookup made during approval.
        source = self._memory._items.get(draft.source_memory_id)
        if (
            source is None
            or source.owner != Owner.user(user_id)
            or source.version != draft.source_version
            or source.status != "active"
            or (source.valid_until is not None and source.valid_until <= now)
            or source.kind != draft.kind
            or source.tier != draft.tier
            or source.sensitivity != draft.sensitivity
        ):
            raise MemoryConflict(0)
        if classify(source.content, source.summary) == "sensitive":
            raise MemoryForbidden

    @staticmethod
    def _check_policy(draft: Submission, rules: SpaceRules) -> None:
        if (
            draft.kind not in MEMORY_KINDS
            or draft.kind == "knowledge"
            or not draft.text.strip()
            or len(draft.text) > 500
            or "\x00" in draft.text
        ):
            raise InvalidMemory
        if (
            draft.sensitivity == "sensitive"
            or draft.sensitivity in rules.forbidden_sensitivity
            or classify(draft.text) == "sensitive"
            or (rules.redact and not draft.redacted)
        ):
            raise MemoryForbidden

    async def _publish(
        self,
        ctx: TenantContext,
        draft: Submission,
        rules: SpaceRules,
        now: datetime,
        work: UnitOfWork,
    ) -> UUID:
        result_id = self._ids()
        published = await self._memory.remember(
            ctx,
            MemoryDraft(
                result_id,
                f"group:{draft.group_id}",
                draft.kind,
                draft.text,
                tier=draft.tier,
                provenance=origin("system", f"memory:{result_id}"),
                sensitivity=draft.sensitivity,
                readers=Readers("none") if rules.reader_policy == "members_only" else None,
            ),
            now,
            work=work,
        )
        return published.id

    async def submit(self, ctx: TenantContext, draft: Submission, now: datetime) -> Proposal:
        async with self._events.unit_of_work(ctx) as work:
            group = await self._group(ctx, draft.group_id)
            self._require_writer(ctx, group)
            rules = self._rules.get(group.id, SpaceRules())
            self._check_version(draft.rules_version, rules.version)
            self._check_policy(draft, rules)
            if draft.bot_id is not None and (
                (ctx.user_id, draft.bot_id) not in self._memory.bots
                or draft.source_memory_id is not None
            ):
                raise MemoryNotFound
            self._check_source(ctx.user_id, draft, now)
            approval = rules.approval(draft.kind)
            if draft.bot_id is not None and approval == "direct":
                approval = "self_confirm"
            proposal = Proposal(
                self._ids(),
                group.id,
                ctx.user_id,
                draft.bot_id,
                draft.text,
                draft.kind,
                "pending",
                approval,
                now,
                source_memory_id=draft.source_memory_id,
            )
            if approval == "direct":
                result = await self._publish(ctx, draft, rules, now, work)
                proposal = replace(
                    proposal,
                    state="approved",
                    result_memory_id=result,
                    decided_by=ctx.user_id,
                    decided_at=now,
                )
            self._proposals[proposal.id] = _Entry(draft, proposal)
            return proposal

    async def proposals(
        self, ctx: TenantContext, group_id: UUID, state: ProposalState | None, now: datetime
    ) -> list[Proposal]:
        group = await self._group(ctx, group_id)
        members = await self._joined(ctx, group)
        found = [
            self._at(row.proposal, members, now)
            for row in self._proposals.values()
            if self._visible(ctx, group, row.proposal)
        ]
        found.sort(key=lambda row: (row.created_at, row.id), reverse=True)
        return [self._view(ctx, row) for row in found if state is None or row.state == state]

    @staticmethod
    def _can_decide(ctx: TenantContext, group: Group, row: Proposal, decision: Decision) -> bool:
        if decision == "withdraw" or row.approval == "self_confirm":
            return ctx.user_id == row.user_id
        return group.role == "owner"

    async def decide(
        self,
        ctx: TenantContext,
        proposal_id: UUID,
        decision: Decision,
        reason: str | None,
        now: datetime,
    ) -> Proposal:
        async with self._events.unit_of_work(ctx) as work:
            entry = self._proposals.get(proposal_id)
            if entry is None:
                raise MemoryNotFound
            group = await self._group(ctx, entry.proposal.group_id)
            row = self._at(entry.proposal, await self._joined(ctx, group), now)
            if not self._visible(ctx, group, row):
                raise MemoryNotFound
            self._require_writer(ctx, group)
            if not self._can_decide(ctx, group, row, decision):
                raise MemoryForbidden
            if row.state != "pending":
                raise MemoryConflict(0)
            result = None
            states: dict[Decision, ProposalState] = {
                "approve": "approved",
                "reject": "rejected",
                "withdraw": "withdrawn",
            }
            if decision == "approve":
                roles = await self._groups.memberships(row.user_id)
                if not any(
                    role.group_id == group.id and role.role in WRITE_ROLES for role in roles
                ):
                    raise MemoryConflict(0)
                if row.bot_id is not None and (row.user_id, row.bot_id) not in self._memory.bots:
                    raise MemoryConflict(0)
                rules = self._rules.get(group.id, SpaceRules())
                self._check_version(entry.draft.rules_version, rules.version)
                self._check_policy(entry.draft, rules)
                self._check_source(row.user_id, entry.draft, now)
                result = await self._publish(ctx, entry.draft, rules, now, work)
            row = replace(
                row,
                state=states[decision],
                decided_by=ctx.user_id,
                decided_at=now,
                reason=reason,
                result_memory_id=result,
            )
            self._proposals[proposal_id] = replace(entry, proposal=row)
            return self._view(ctx, row)
