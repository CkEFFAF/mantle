"""In-memory experiment event store with the Postgres behaviour."""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .research_events_protocol import (
    MERGED_KINDS,
    ClassRule,
    Event,
    EventNotFound,
    check_event,
    check_rule,
)


class InMemoryEventStore:
    def __init__(self) -> None:
        self._events: dict[tuple[UUID, UUID], Event] = {}
        self._rules: dict[tuple[UUID, UUID], ClassRule] = {}
        self.experiments: set[tuple[UUID, UUID]] = set()

    async def add(self, ctx: TenantContext, event: Event, now: datetime) -> tuple[Event, bool]:
        check_event(event)
        key = (ctx.user_id, event.id)
        if key in self._events:
            return self._events[key], False
        if event.run_id is not None and (ctx.user_id, event.run_id) not in self.experiments:
            raise EventNotFound
        if event.kind in MERGED_KINDS and event.run_id is not None:
            for k, old in self._events.items():
                if (
                    k[0] == ctx.user_id
                    and old.run_id == event.run_id
                    and old.kind == event.kind
                    and (old.fingerprint or "") == (event.fingerprint or "")
                ):
                    merged = replace(
                        old,
                        sources=old.sources
                        if event.source in old.sources
                        else (*old.sources, event.source),
                        payload={**event.payload, **old.payload},
                        stderr_ref=old.stderr_ref or event.stderr_ref,
                    )
                    self._events[k] = merged
                    return merged, False
        saved = replace(event, sources=(event.source,), created_at=event.created_at or now)
        self._events[key] = saved
        return saved, True

    async def events(
        self,
        ctx: TenantContext,
        *,
        run_id: UUID | None = None,
        scope_id: str | None = None,
        kind: str | None = None,
        limit: int = 200,
        timeline: bool = False,
    ) -> list[Event]:
        limit = max(1, min(limit, 1000))
        rows = [
            e
            for (o, _), e in self._events.items()
            if o == ctx.user_id
            and (run_id is None or e.run_id == run_id)
            and (scope_id is None or e.scope_id == scope_id)
            and (kind is None or e.kind == kind)
        ]
        if run_id is not None:
            # SDK and supervisor each count their own seq: order by when it happened, then seq
            rows.sort(key=lambda e: (e.created_at or datetime.min, e.seq, e.id))
            if not timeline:
                rows.sort(key=lambda e: e.seq)
        else:
            rows.sort(key=lambda e: e.id)
            rows.sort(key=lambda e: e.created_at or datetime.min, reverse=True)
        return rows[:limit]

    async def by_fingerprint(
        self, ctx: TenantContext, scope_id: str, fingerprint: str
    ) -> list[Event]:
        rows = [
            e
            for (o, _), e in self._events.items()
            if o == ctx.user_id
            and e.scope_id == scope_id
            and e.fingerprint == fingerprint
            and e.kind == "exp.run.error"
        ]
        return sorted(rows, key=lambda e: e.created_at or datetime.min, reverse=True)[:50]

    async def purge(self, ctx: TenantContext, before: datetime) -> int:
        gone = [
            k
            for k, e in self._events.items()
            if k[0] == ctx.user_id and e.created_at and e.created_at < before
        ]
        for k in gone:
            del self._events[k]
        return len(gone)

    async def rules(self, ctx: TenantContext, scope_id: str) -> list[ClassRule]:
        return [
            r for (o, _), r in self._rules.items() if o == ctx.user_id and r.scope_id == scope_id
        ]

    async def save_rule(self, ctx: TenantContext, rule: ClassRule, now: datetime) -> ClassRule:
        check_rule(rule)
        key = (ctx.user_id, rule.id)
        old = self._rules.get(key)
        saved = replace(
            rule,
            scope_id=old.scope_id if old else rule.scope_id,
            version=(old.version + 1) if old else 1,
        )
        self._rules[key] = saved
        return saved

    async def delete_rule(self, ctx: TenantContext, rule_id: UUID) -> None:
        if self._rules.pop((ctx.user_id, rule_id), None) is None:
            raise EventNotFound
