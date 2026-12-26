"""Stop rules, research documents and bot reading state (m32 §2.5, §4.4, §4.14; R-04, R-08).

Stop rules are changed only from a browser session; the SDK reads the rules that apply to a
variant and judges them locally. ``below_baseline`` may reference reproduced baselines only.
"""

import sys
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel

from .protocol import UnitOfWork
from .research_protocol import IDEA_SLUG, VARIANT_SLUG

RULE_OPS = ("below_baseline", "nonfinite", "no_improve", "below_value", "overfit")
SERVER_OPS = frozenset({"overfit"})
"""Judged by Mantle from the numbers it has, for any training; never sent to the SDK (0024 §4)."""
MAIN_METRIC = "primary"
"""In an ``overfit`` rule: the main metric of the project's record template."""


class RuleNotFound(LookupError):
    pass


class RuleConflict(ValueError):
    def __init__(self, current: int) -> None:
        super().__init__("version_conflict")
        self.current = current


class InvalidRule(ValueError):
    """The message names the field."""


@dataclass(frozen=True, slots=True)
class StopRule:
    id: UUID
    scope_id: str
    code: str
    rule: JsonObject
    applies_to: JsonObject = field(default_factory=dict)
    enabled: bool = True
    doc_id: UUID | None = None
    version: int = 1
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ResearchDoc:
    id: UUID
    scope_id: str
    entry_id: UUID
    code: str
    kind: Literal["domain", "manual"]
    bot_onboarding: bool = False
    priority: int = 0
    revision: int = 1
    summary: str = ""
    version: int = 1
    revised_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class OnboardingDoc:
    """An onboarding document with its library title and current text (m32 §4.14).

    ``text`` is the extracted plain text of the entry's current version, or None when there is
    none to read (encrypted, binary, folder); readers then fall back to ``doc.summary``.
    """

    doc: ResearchDoc
    title: str = field(repr=False)
    text: str | None = field(repr=False)
    trust: TrustLevel = "untrusted"


@dataclass(frozen=True, slots=True)
class BotRead:
    bot_id: UUID
    doc_id: UUID
    revision_read: int
    read_at: datetime
    run_id: UUID | None = None


def check_rule(rule: StopRule) -> None:
    body = rule.rule
    op = body.get("op")
    if (
        op not in RULE_OPS
        or not isinstance(body.get("metric"), str)
        or not str(body["metric"]).strip()
        or len(str(body["metric"])) > 128
    ):
        raise InvalidRule("rule")
    step = body.get("at_step")
    if op in ("below_baseline", "below_value") and (type(step) is not int or step < 0):
        raise InvalidRule("at_step")
    value = body.get("value")
    if op == "below_value" and (
        not isinstance(value, int | float)
        or isinstance(value, bool)
        or not -sys.float_info.max <= value <= sys.float_info.max
    ):
        raise InvalidRule("value")
    for flag in ("same_step", "and_below_parent_same_step"):
        if flag in body and type(body[flag]) is not bool:
            raise InvalidRule(flag)
    if op == "below_baseline" and not isinstance(body.get("baseline"), str):
        raise InvalidRule("baseline")
    patience = body.get("patience")
    if op == "no_improve" and not (type(patience) is int and 1 <= patience <= 10000):
        raise InvalidRule("patience")
    if op == "overfit":
        drop = body.get("drop", 0.0)
        if not (type(patience) is int and 2 <= patience <= 1000):
            raise InvalidRule("patience")
        if not isinstance(drop, int | float) or isinstance(drop, bool) or not 0 <= drop < 1:
            raise InvalidRule("drop")
        if body.get("goal", "max") not in ("max", "min"):
            raise InvalidRule("goal")
        if body.get("then", "stop") not in ("stop", "tell"):
            raise InvalidRule("then")
    elif set(body) & {"drop", "goal", "then"}:
        raise InvalidRule("rule")
    extra = set(body) - {
        "op",
        "drop",
        "goal",
        "then",
        "metric",
        "at_step",
        "value",
        "baseline",
        "same_step",
        "patience",
        "and_below_parent_same_step",
    }
    if extra:
        raise InvalidRule("rule")
    selection = rule.applies_to
    if (
        set(selection) - {"ideas", "variants", "derived_only"}
        or type(selection.get("derived_only", False)) is not bool
    ):
        raise InvalidRule("applies_to")
    for key in ("ideas", "variants"):
        if key not in selection:
            continue
        items = selection[key]
        if not isinstance(items, list) or not items:
            raise InvalidRule("applies_to")
        for item in items:
            if not isinstance(item, str):
                raise InvalidRule("applies_to")
            idea, sep, variant = item.partition("/")
            if IDEA_SLUG.fullmatch(idea) is None or (
                (not sep or VARIANT_SLUG.fullmatch(variant) is None)
                if key == "variants"
                else bool(sep)
            ):
                raise InvalidRule("applies_to")


def applies(rule: StopRule, idea_slug: str | None, variant_ref: str | None, derived: bool) -> bool:
    scope = rule.applies_to
    ideas, variants = scope.get("ideas"), scope.get("variants")
    if scope.get("derived_only") and not derived:
        return False
    if isinstance(ideas, list) and ideas and idea_slug not in ideas:
        return False
    return not (isinstance(variants, list) and variants and variant_ref not in variants)


class RuleStore(Protocol):
    async def get_rule(self, ctx: TenantContext, rule_id: UUID) -> StopRule: ...

    async def rules(self, ctx: TenantContext, scope_id: str) -> list[StopRule]: ...

    async def save_rule(
        self, ctx: TenantContext, rule: StopRule, now: datetime, *, expected: int | None = None
    ) -> StopRule: ...

    async def delete_rule(
        self, ctx: TenantContext, rule_id: UUID, *, expected: int | None = None
    ) -> None: ...

    async def docs(self, ctx: TenantContext, scope_id: str) -> list[ResearchDoc]: ...

    async def get_doc(self, ctx: TenantContext, doc_id: UUID) -> ResearchDoc: ...

    async def save_doc(
        self, ctx: TenantContext, doc: ResearchDoc, now: datetime, *, expected: int | None = None
    ) -> ResearchDoc: ...

    async def bump_revision(
        self,
        ctx: TenantContext,
        entry_id: UUID,
        now: datetime,
        debounce_s: int = 30,
        *,
        changed_at: datetime | None = None,
        work: UnitOfWork | None = None,
    ) -> list[ResearchDoc]:
        """Advance only after a quiet interval and never replay an already covered change."""
        ...

    async def mark_read(self, ctx: TenantContext, read: BotRead) -> BotRead: ...

    async def reads(self, ctx: TenantContext, bot_id: UUID) -> list[BotRead]: ...

    async def onboarding(self, ctx: TenantContext, scope_id: str) -> list[OnboardingDoc]:
        """Up to 20 ``bot_onboarding`` documents of the project, in priority order."""
        ...
