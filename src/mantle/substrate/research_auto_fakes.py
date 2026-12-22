"""In-memory automatic handling store with the Postgres behaviour."""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .research_auto_protocol import (
    AutoConflict,
    AutoNotFound,
    AutoNotice,
    AutoRule,
    Firing,
    StopRequest,
    StopState,
    check_rule,
    notice_baseline,
    reservation,
)


class InMemoryAutoStore:
    def __init__(self) -> None:
        self._rules: dict[tuple[UUID, UUID], AutoRule] = {}
        self._firings: dict[tuple[UUID, UUID], Firing] = {}
        self.active_projects: set[tuple[UUID, str]] = set()
        self.run_projects: dict[tuple[UUID, UUID], str] = {}
        self.experiments: set[tuple[UUID, UUID]] = set()
        self.items: set[tuple[UUID, UUID]] = set()
        self._stops: dict[tuple[UUID, UUID], StopRequest] = {}

    async def rules(self, ctx: TenantContext, scope_id: str) -> list[AutoRule]:
        return [
            r for (o, _), r in self._rules.items() if o == ctx.user_id and r.scope_id == scope_id
        ]

    async def save_rule(
        self, ctx: TenantContext, rule: AutoRule, now: datetime, *, expected: int | None = None
    ) -> AutoRule:
        check_rule(rule)
        key = (ctx.user_id, rule.id)
        old = self._rules.get(key)
        if expected is None:
            if old is not None:
                raise AutoConflict(old.version)
            saved = replace(rule, version=1)
        else:
            if old is None:
                raise AutoNotFound
            if old.version != expected:
                raise AutoConflict(old.version)
            saved = replace(
                rule, scope_id=old.scope_id, template=old.template, version=old.version + 1
            )
        self._rules[key] = saved
        return saved

    async def delete_rule(
        self, ctx: TenantContext, rule_id: UUID, *, expected: int | None = None
    ) -> None:
        old = self._rules.get((ctx.user_id, rule_id))
        if old is None:
            raise AutoNotFound
        if expected is not None and old.version != expected:
            raise AutoConflict(old.version)
        del self._rules[ctx.user_id, rule_id]
        for key in [
            k for k, f in self._firings.items() if k[0] == ctx.user_id and f.rule_id == rule_id
        ]:
            del self._firings[key]

    async def record(self, ctx: TenantContext, firing: Firing, now: datetime) -> Firing | None:
        if (ctx.user_id, firing.rule_id) not in self._rules:
            raise AutoNotFound
        if any(
            o == ctx.user_id and f.dedupe_key == firing.dedupe_key
            for (o, _), f in self._firings.items()
        ):
            return None
        saved = replace(firing, created_at=now)
        self._firings[(ctx.user_id, firing.id)] = saved
        return saved

    async def finish_firing(self, ctx: TenantContext, result: Firing) -> Firing:
        key = (ctx.user_id, result.id)
        stored = self._firings.get(key)
        if stored is None or not reservation(stored):
            raise AutoNotFound
        saved = replace(stored, outcome=result.outcome, actions=result.actions)
        self._firings[key] = saved
        return saved

    async def firings(
        self,
        ctx: TenantContext,
        *,
        rule_id: UUID | None = None,
        run_id: UUID | None = None,
        since: datetime | None = None,
        limit: int = 200,
    ) -> list[Firing]:
        rows = [
            f
            for (o, _), f in self._firings.items()
            if o == ctx.user_id
            and (rule_id is None or f.rule_id == rule_id)
            and (run_id is None or f.run_id == run_id)
            and (since is None or (f.created_at is not None and f.created_at >= since))
        ]
        return sorted(rows, key=lambda f: f.created_at or datetime.min, reverse=True)[
            : max(1, min(limit, 1000))
        ]

    async def notices(
        self, ctx: TenantContext, *, scope_id: str | None, since: datetime, limit: int = 1000
    ) -> list[AutoNotice]:
        rows = []
        for (owner, _), f in self._firings.items():
            if owner != ctx.user_id or f.created_at is None or f.created_at < since:
                continue
            rule = self._rules.get((owner, f.rule_id))
            if rule is None or (owner, rule.scope_id) not in self.active_projects:
                continue
            if scope_id is not None and rule.scope_id != scope_id:
                continue
            baseline = notice_baseline(f)
            if baseline is None:
                continue
            run = f.run_id
            if run is not None and self.run_projects.get((owner, run)) != rule.scope_id:
                run = None
            rows.append(AutoNotice(rule.scope_id, f.id, f.rule_id, f.created_at, run, baseline))
        rows.sort(key=lambda n: (n.at, n.firing_id), reverse=True)
        return rows[: max(1, min(limit, 1000))]

    async def request_stop(
        self, ctx: TenantContext, stop: StopRequest, now: datetime
    ) -> StopRequest:
        if (stop.run_id is not None and (ctx.user_id, stop.run_id) not in self.experiments) or (
            stop.queue_item_id is not None and (ctx.user_id, stop.queue_item_id) not in self.items
        ):
            raise AutoNotFound
        saved = replace(stop, version=1, created_at=now)
        self._stops[(ctx.user_id, stop.id)] = saved
        return saved

    async def stops(
        self,
        ctx: TenantContext,
        *,
        scope_id: str | None = None,
        states: tuple[str, ...] = ("requested", "approved"),
    ) -> list[StopRequest]:
        rows = [
            s
            for (o, _), s in self._stops.items()
            if o == ctx.user_id
            and (scope_id is None or s.scope_id == scope_id)
            and s.state in states
        ]
        return sorted(rows, key=lambda s: s.created_at or datetime.min, reverse=True)

    async def set_stop(
        self, ctx: TenantContext, stop_id: UUID, state: StopState, expected: int
    ) -> StopRequest:
        old = self._stops.get((ctx.user_id, stop_id))
        if old is None:
            raise AutoNotFound
        if old.version != expected:
            raise AutoConflict(old.version)
        if not (
            (old.state == "requested" and state in ("approved", "rejected"))
            or (old.state == "approved" and state == "delivered")
        ):
            raise AutoConflict(old.version)
        saved = replace(old, state=state, version=old.version + 1)
        self._stops[(ctx.user_id, stop_id)] = saved
        return saved
