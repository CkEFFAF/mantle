"""Look at the validation curve of every running experiment, and stop one that only gets worse
(0024 §4).

It reads the numbers Mantle has, so it does not matter whether the script logs them with the SDK
or they are imported. No model is asked whether to stop: that is arithmetic. Its bot judges what
it means afterwards.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from uuid import UUID

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.fabric.links import DeviceLinks, DeviceUnavailable
from mantle.research.metric_names import match
from mantle.research.overfit import DROP, PATIENCE, trend
from mantle.research.rules import Rules
from mantle.substrate.background_protocol import BackgroundCommand, BackgroundStore, Course
from mantle.substrate.database import CONNECTION_ERRORS
from mantle.substrate.research_records_protocol import ExpRecordStore
from mantle.substrate.research_rules_protocol import (
    MAIN_METRIC,
    InvalidRule,
    StopRule,
    applies,
    check_rule,
)

_LOG = logging.getLogger(__name__)
_LOOK_S = 60.0
_POINTS = 4000
DEFAULT_RULE: JsonObject = {
    "op": "overfit",
    "metric": MAIN_METRIC,
    "patience": PATIENCE,
    "drop": DROP,
    "then": "stop",
}
"""What counts in a project that has no such rule. It becomes a rule of the project the first time
it stops something, so that stop names a rule the owner can change or switch off."""


@dataclass(frozen=True, slots=True)
class Policy:
    body: JsonObject
    rule: StopRule | None
    acts: bool
    """``False``: switched off. The curve is still shown."""


class Courses:
    """Where the main validation metric of a run is going, by the project's own rule."""

    def __init__(self, rules: Rules, records: ExpRecordStore) -> None:
        self._rules, self._records = rules, records

    async def _policy(self, ctx: TenantContext, scope: str, variant_id: UUID | None) -> Policy:
        idea_slug = ref = None
        derived = False
        if variant_id is not None:
            variant = await self._rules.archive.get_variant(ctx, variant_id)
            idea = await self._rules.archive.get_idea(ctx, variant.idea_id)
            idea_slug, ref = idea.slug, f"{idea.slug}/{variant.slug}"
            derived = variant.parent_id is not None
        off = None
        for rule in await self._rules.store.rules(ctx, scope):
            if rule.rule.get("op") != "overfit" or not applies(rule, idea_slug, ref, derived):
                continue
            try:
                check_rule(rule)
            except InvalidRule:
                continue
            if rule.enabled:
                return Policy(rule.rule, rule, True)
            off = off or rule
        return Policy(off.rule, off, False) if off else Policy(DEFAULT_RULE, None, True)

    async def _metric(
        self,
        ctx: TenantContext,
        scope: str,
        variant_id: UUID | None,
        said: JsonObject,
        body: JsonObject,
    ) -> tuple[str | None, str]:
        """The curve to look at, and whether more or less is better."""
        name, goal = str(body.get("metric") or MAIN_METRIC), body.get("goal")
        if name == MAIN_METRIC:
            spec: JsonObject = {}
            for subject, key in (("project", None), ("variant", variant_id)):
                if subject == "variant" and key is None:
                    continue
                found = await self._records.get(ctx, scope, subject, key)  # type: ignore[arg-type]
                spec |= dict(found.spec) if found else {}
            name = str(spec.get("primary") or said.get("metric") or "")
            if not name:
                return None, "max"
            listed = spec.get("metrics")
            for item in listed if isinstance(listed, list) else []:
                if isinstance(item, dict) and item.get("key") == name:
                    goal = goal or item.get("goal")
            if name == said.get("metric"):
                goal = goal or said.get("direction")
        return name, "min" if goal == "min" else "max"

    async def of(
        self,
        ctx: TenantContext,
        scope: str,
        run_id: UUID,
        variant_id: UUID | None,
        goal: JsonObject | None = None,
    ) -> tuple[Course, Policy] | None:
        """``None`` before there is a curve to read."""
        policy = await self._policy(ctx, scope, variant_id)
        name, way = await self._metric(ctx, scope, variant_id, goal or {}, policy.body)
        if name is None:
            return None
        experiments = self._rules.experiments
        key = match(name, [k.key for k in await experiments.keys(ctx, run_id)])
        if key is None:
            return None
        curve = (await experiments.series(ctx, run_id, [key], _POINTS)).get(key, [])
        found = trend(
            [(p.step, p.value) for p in curve],
            goal=way,
            patience=int(str(policy.body["patience"])),
            drop=float(str(policy.body.get("drop", DROP))),
        )
        if found is None:
            return None
        return Course(found.way, key, found.best_step, found.best, found.since), policy


class TrainingWatch:
    def __init__(
        self,
        links: DeviceLinks,
        store: BackgroundStore,
        rules: Rules,
        records: ExpRecordStore,
        clock: Clock,
        ids: IdSource,
        grace_s: int,
    ) -> None:
        self._links, self._store, self._rules = links, store, rules
        self._courses = Courses(rules, records)
        self._clock, self._ids, self._grace_s = clock, ids, grace_s
        self._next: dict[UUID, float] = {}
        self._asked: set[UUID] = set()
        self._busy: dict[UUID, asyncio.Task[None]] = {}

    def look(self, ctx: TenantContext, rows: list[BackgroundCommand]) -> None:
        now = time.monotonic()
        for row in rows:
            if (
                row.status != "running"
                or row.run_id is None
                or row.scope_id is None
                or row.id in self._busy
                or self._next.get(row.id, 0) > now
            ):
                continue
            self._next[row.id] = now + _LOOK_S
            task = asyncio.create_task(self._follow(ctx, row), name="mantle-training-watch")
            self._busy[row.id] = task
            task.add_done_callback(lambda _, key=row.id: self._busy.pop(key, None))  # type: ignore[misc]
        self._next = {key: at for key, at in self._next.items() if at > now - 10 * _LOOK_S}

    async def _follow(self, ctx: TenantContext, row: BackgroundCommand) -> None:
        try:
            await self.check(ctx, row)
        except (DeviceUnavailable, TimeoutError, *CONNECTION_ERRORS):
            return  # Asked again in the next round.
        except Exception as error:  # noqa: BLE001 - one run must not stop the others.
            _LOG.warning("Looking at a training failed (%s)", type(error).__name__)

    async def check(self, ctx: TenantContext, row: BackgroundCommand) -> None:
        assert row.run_id is not None and row.scope_id is not None
        found = await self._courses.of(ctx, row.scope_id, row.run_id, row.variant_id, row.goal)
        if found is None:
            return
        course, policy = found
        acts = policy.acts and row.auto_stop and row.stopped_by is None
        stops = acts and course.way == "down" and policy.body.get("then", "stop") == "stop"
        await self._store.course(ctx, row.id, course, self._clock.now(), ask=acts and not stops)
        # A device that did not answer is asked again.
        if stops or row.stopped_by == "rule" and row.id not in self._asked:
            await self._stop(ctx, row, policy, f"{course.metric} 在第 {course.best_step} 步后变差")

    async def _stop(
        self, ctx: TenantContext, row: BackgroundCommand, policy: Policy, why: str
    ) -> None:
        if row.stopped_by is None:
            assert row.scope_id is not None
            rule = policy.rule or await self._rules.add(ctx, row.scope_id, dict(DEFAULT_RULE))
            await self._store.stopping(ctx, row.id, "rule", analyse=True, rule_id=rule.id)
        reply = await self._links.invoke(
            ctx.user_id,
            row.device_id,
            "background.stop",
            {"id": str(row.id), "grace_s": self._grace_s, "reason": why[:300]},
            run_id=self._ids(),
            timeout_s=30,
        )
        if reply.ok:
            self._asked.add(row.id)

    async def close(self) -> None:
        busy = [*self._busy.values()]
        for task in busy:
            task.cancel()
        await asyncio.gather(*busy, return_exceptions=True)
