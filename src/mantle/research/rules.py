"""Stop rules and research documents (m32 §4.4, §4.14; R-04, R-08).

``applicable`` returns the rules for a variant, resolved for the SDK: a ``below_baseline`` rule
gets the reproduced baseline's value at its step (or its final value) as ``target``. Reported
baselines cannot back a stop rule.
"""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_protocol import Bot, BotStore
from mantle.substrate.experiments_protocol import ExperimentStore
from mantle.substrate.research_findings_protocol import FindingStore
from mantle.substrate.research_protocol import ResearchNotFound, ResearchStore, check_scope
from mantle.substrate.research_rules_protocol import (
    SERVER_OPS,
    BotRead,
    InvalidRule,
    OnboardingDoc,
    ResearchDoc,
    RuleStore,
    StopRule,
    applies,
    check_rule,
)

from .metric_names import value_of


class Rules:
    def __init__(
        self,
        store: RuleStore,
        archive: ResearchStore,
        findings: FindingStore,
        experiments: ExperimentStore,
        ids: Callable[[], UUID],
        now: Callable[[], datetime],
        bots: BotStore,
        *,
        allow_onboarding: Callable[[Bot, str, datetime], bool] | None = None,
    ) -> None:
        self._bots = bots
        self._allow_onboarding = allow_onboarding
        self.store, self.archive, self.findings, self.experiments = (
            store,
            archive,
            findings,
            experiments,
        )
        self._ids, self._now = ids, now

    async def _baseline_ok(self, ctx: TenantContext, scope_id: str, body: JsonObject) -> None:
        if body.get("op") != "below_baseline":
            return
        code = body.get("baseline")
        found = [b for b in await self.findings.baselines(ctx, scope_id) if b.code == code]
        if not found or found[0].source != "reproduced":
            raise InvalidRule("baseline")

    async def add(
        self,
        ctx: TenantContext,
        scope_id: str,
        rule: JsonObject,
        applies_to: JsonObject | None = None,
        *,
        enabled: bool = True,
    ) -> StopRule:
        check_scope(ctx, scope_id)
        await self._baseline_ok(ctx, scope_id, rule)
        existing = await self.store.rules(ctx, scope_id)
        numbers = [int(r.code[1:]) for r in existing if r.code[1:].isdigit()]
        code = f"R{(max(numbers) + 1) if numbers else 1}"
        return await self.store.save_rule(
            ctx,
            StopRule(self._ids(), scope_id, code, dict(rule), dict(applies_to or {}), enabled),
            self._now(),
        )

    async def update(self, ctx: TenantContext, rule: StopRule, expected: int) -> StopRule:
        await self._baseline_ok(ctx, rule.scope_id, rule.rule)
        return await self.store.save_rule(ctx, rule, self._now(), expected=expected)

    async def applicable(
        self, ctx: TenantContext, scope_id: str, variant_id: UUID | None
    ) -> list[dict[str, Any]]:
        check_scope(ctx, scope_id)
        idea_slug = variant_ref = None
        derived = False
        if variant_id is not None:
            variant = await self.archive.get_variant(ctx, variant_id)
            idea = await self.archive.get_idea(ctx, variant.idea_id)
            if idea.scope_id != scope_id:
                raise ResearchNotFound
            idea_slug, variant_ref, derived = (
                idea.slug,
                f"{idea.slug}/{variant.slug}",
                variant.parent_id is not None,
            )
        baselines = {b.code: b for b in await self.findings.baselines(ctx, scope_id)}
        out: list[dict[str, Any]] = []
        for rule in await self.store.rules(ctx, scope_id):
            # Legacy rows may predate selector validation. Never apply an invalid
            # restriction as a project-wide rule.
            try:
                check_rule(rule)
            except InvalidRule:
                continue
            if rule.rule.get("op") in SERVER_OPS:
                continue
            if not rule.enabled or not applies(rule, idea_slug, variant_ref, derived):
                continue
            body: dict[str, Any] = dict(rule.rule)
            if body.get("op") == "below_baseline":
                baseline = baselines.get(str(body.get("baseline")))
                if baseline is None or baseline.source != "reproduced":
                    continue
                metric, step = str(body["metric"]), int(body["at_step"])
                target = value_of(baseline.metrics, metric)
                if body.get("same_step", True) and baseline.run_id is not None:
                    series = await self.experiments.series(
                        ctx, baseline.run_id, [metric], 1_000_000
                    )
                    hit = next((p for p in series.get(metric, []) if p.step == step), None)
                    target = hit.value if hit is not None else None
                if not isinstance(target, int | float):
                    continue
                body["target"] = float(target)
            out.append({"id": str(rule.id), "code": rule.code, "enabled": True, "rule": body})
        return out

    async def register_doc(
        self,
        ctx: TenantContext,
        scope_id: str,
        entry_id: UUID,
        kind: str,
        *,
        summary: str = "",
        bot_onboarding: bool = False,
        priority: int = 0,
    ) -> ResearchDoc:
        check_scope(ctx, scope_id)
        if kind not in ("domain", "manual"):
            raise InvalidRule("kind")
        prefix: Literal["D", "M"] = "D" if kind == "domain" else "M"
        number = await self.archive.next_code(ctx, scope_id, prefix)
        return await self.store.save_doc(
            ctx,
            ResearchDoc(
                self._ids(),
                scope_id,
                entry_id,
                f"{prefix}-{number:02d}",
                "domain" if kind == "domain" else "manual",
                bot_onboarding,
                priority,
                summary=summary,
            ),
            self._now(),
        )

    async def update_doc(
        self, ctx: TenantContext, doc_id: UUID, expected: int, **changes: Any
    ) -> ResearchDoc:
        doc = await self.store.get_doc(ctx, doc_id)
        return await self.store.save_doc(
            ctx, replace(doc, **changes), self._now(), expected=expected
        )

    async def _require_member(self, ctx: TenantContext, bot_id: UUID, scope_id: str) -> Bot:
        check_scope(ctx, scope_id)
        bot = await self._bots.get(ctx, bot_id)
        if bot is None or scope_id not in bot.projects:
            raise ResearchNotFound
        return bot

    async def knowledge(
        self, ctx: TenantContext, bot_id: UUID, scope_id: str
    ) -> list[dict[str, Any]]:
        await self._require_member(ctx, bot_id, scope_id)
        reads = {r.doc_id: r for r in await self.store.reads(ctx, bot_id)}
        out = []
        for doc in await self.store.docs(ctx, scope_id):
            read = reads.get(doc.id)
            out.append(
                {
                    "doc_id": str(doc.id),
                    "code": doc.code,
                    "kind": doc.kind,
                    "onboarding": doc.bot_onboarding,
                    "revision": doc.revision,
                    "revision_read": read.revision_read if read else None,
                    "stale": read is None or read.revision_read < doc.revision,
                    "read_at": read.read_at.isoformat() if read else None,
                }
            )
        return out

    async def onboarding(
        self, ctx: TenantContext, bot_id: UUID, scope_id: str, run_id: UUID | None = None
    ) -> list[tuple[OnboardingDoc, bool]]:
        """The project's onboarding documents for one of its bots, marked as read (§4.14).

        Each item carries whether the bot had not read this revision before (``True`` = new or
        changed since its last read), so callers can point out what changed.
        """
        bot = await self._require_member(ctx, bot_id, scope_id)
        if bot.status != "active" or (
            self._allow_onboarding is not None
            and not self._allow_onboarding(bot, scope_id, self._now())
        ):
            raise ResearchNotFound
        reads = {r.doc_id: r.revision_read for r in await self.store.reads(ctx, bot_id)}
        out = []
        for item in await self.store.onboarding(ctx, scope_id):
            fresh = reads.get(item.doc.id, 0) < item.doc.revision
            if fresh:
                await self.store.mark_read(
                    ctx, BotRead(bot_id, item.doc.id, item.doc.revision, self._now(), run_id)
                )
            out.append((item, fresh))
        return out

    async def mark_read(
        self, ctx: TenantContext, bot_id: UUID, doc_id: UUID, run_id: UUID | None = None
    ) -> BotRead:
        doc = await self.store.get_doc(ctx, doc_id)
        await self._require_member(ctx, bot_id, doc.scope_id)
        return await self.store.mark_read(
            ctx, BotRead(bot_id, doc.id, doc.revision, self._now(), run_id)
        )
