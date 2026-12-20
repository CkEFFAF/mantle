"""Stop rules, research documents and bot reading state (m32 §2.5, §4.4, §4.14; R-04, R-08).

Stop rules are changed only from a browser session; the SDK reads the rules that apply to a
variant and judges them locally. ``below_baseline`` may reference reproduced baselines only.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork

RULE_OPS = ("below_baseline", "nonfinite", "no_improve", "below_value")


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
        or not 0 < len(str(body["metric"])) <= 128
    ):
        raise InvalidRule("rule")
    if op in ("below_baseline", "below_value") and not isinstance(body.get("at_step"), int):
        raise InvalidRule("at_step")
    if op == "below_value" and not isinstance(body.get("value"), int | float):
        raise InvalidRule("value")
    if op == "below_baseline" and not isinstance(body.get("baseline"), str):
        raise InvalidRule("baseline")
    patience = body.get("patience")
    if op == "no_improve" and not (type(patience) is int and 1 <= patience <= 10000):
        raise InvalidRule("patience")
    extra = set(body) - {
        "op",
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
    if set(rule.applies_to) - {"ideas", "variants", "derived_only"}:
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
    async def rules(self, ctx: TenantContext, scope_id: str) -> list[StopRule]: ...

    async def save_rule(
        self, ctx: TenantContext, rule: StopRule, now: datetime, *, expected: int | None = None
    ) -> StopRule: ...

    async def delete_rule(self, ctx: TenantContext, rule_id: UUID) -> None: ...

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
