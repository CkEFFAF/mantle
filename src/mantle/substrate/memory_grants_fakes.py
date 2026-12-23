"""Deterministic consent store. Seed eligible memories and live runs per owner."""

from dataclasses import dataclass, field, replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .memory_grants_protocol import Decision, MemoryGrant
from .memory_protocol import InvalidMemory, MemoryConflict, MemoryNotFound


@dataclass(slots=True)
class FakeMemoryGrantStore:
    eligible: dict[tuple[UUID, UUID, UUID], int] = field(default_factory=dict)
    live: set[tuple[UUID, UUID, UUID]] = field(default_factory=set)
    scopes: dict[UUID, str] = field(default_factory=dict)
    requested: set[tuple[UUID, UUID]] = field(default_factory=set)
    entries: dict[tuple[UUID, UUID, UUID, UUID | None], MemoryGrant] = field(default_factory=dict)

    async def request(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        run_id: UUID,
        memory_ids: tuple[UUID, ...],
        now: datetime,
    ) -> bool:
        user = ctx.user_id
        if (user, bot_id, run_id) not in self.live or (user, run_id) in self.requested:
            return False
        added = False
        for memory in tuple(dict.fromkeys(memory_ids))[:32]:
            version = self.eligible.get((user, memory, bot_id))
            if version is None:
                continue
            self.requested.add((user, run_id))
            active = self.entries.get((user, memory, bot_id, None))
            if active is not None and active.version == version:
                continue
            self.entries[user, memory, bot_id, run_id] = MemoryGrant(
                memory, version, bot_id, run_id, "pending", now
            )
            added = True
        return added

    async def grants(
        self,
        ctx: TenantContext,
        now: datetime,
        *,
        memory_id: UUID | None = None,
        roots: tuple[str, ...] | None = None,
    ) -> tuple[MemoryGrant, ...]:
        rows = [
            g
            for (u, m, b, r), g in self.entries.items()
            if u == ctx.user_id
            and (memory_id is None or m == memory_id)
            and (
                roots is None
                or any(
                    self.scopes.get(m, f"user:{u}") == root
                    or self.scopes.get(m, f"user:{u}").startswith(root + "/")
                    for root in roots
                )
            )
            and self.eligible.get((u, m, b)) == g.version
            and (r is None or (u, b, r) in self.live)
        ]
        rows.sort(
            key=lambda g: (
                g.state != "pending",
                -g.created_at.timestamp(),
                g.memory_id,
                g.bot_id,
                g.run_id or UUID(int=0),
            )
        )
        return tuple(rows[:500])

    async def decide(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        bot_id: UUID,
        decision: Decision,
        now: datetime,
        *,
        run_id: UUID | None = None,
        version: int | None = None,
    ) -> None:
        key = (ctx.user_id, memory_id, bot_id)
        keys = [k for k in self.entries if k[:3] == key]
        if decision == "revoke":
            if not keys:
                raise MemoryNotFound
            for k in keys:
                del self.entries[k]
            return
        current = self.eligible.get(key)
        if current is None:
            raise MemoryNotFound
        if version is not None and version != current:
            raise MemoryConflict(current)
        if decision != "always" or run_id is not None:
            pending = [
                k
                for k in keys
                if self.entries[k].state == "pending"
                and self.entries[k].version == current
                and k[3] is not None
                and (k[0], k[2], k[3]) in self.live
                and (run_id is None or k[3] == run_id)
            ]
            if not pending:
                raise MemoryNotFound
            if len(pending) != 1:
                raise InvalidMemory
            if decision == "once":
                self.entries[pending[0]] = replace(self.entries[pending[0]], state="approved")
                return
            if decision == "deny":
                del self.entries[pending[0]]
                return
        if decision != "always":
            raise InvalidMemory
        for k in keys:
            del self.entries[k]
        self.entries[(*key, None)] = MemoryGrant(memory_id, current, bot_id, None, "approved", now)
