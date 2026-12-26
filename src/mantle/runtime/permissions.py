"""Bot action policy, independent of device grants and local enforcement."""

import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import lru_cache
from uuid import UUID

from mantle.core.permissions import (
    LOCKED_ACTIONS,
    RESEARCH_ACTIONS,
    ActionClass,
    Policy,
    Unit,
    Verdict,
)
from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.core.trust import RefId
from mantle.substrate.bots_protocol import Bot, BotStore
from mantle.substrate.events_protocol import EventActor, EventDraft, EventLog
from mantle.substrate.protocol import Owner

ASK = frozenset(
    {
        "files.write",
        "device.exec",
        "trigger.create",
        "agent.elevate",
        "external.send",
        "spend",
        "delete",
        "share.outside_project",
    }
)
HIGH_RISK = ASK | {"job.launch", "job.move", "record.write", "memory.write"}
_PRIORITY = {"allow": 0, "ask": 1, "deny": 2}


@dataclass(frozen=True, slots=True)
class Amount:
    unit: Unit
    amount: float
    # Only the trusted caller may supply a metered total. Missing usage cannot
    # be interpreted as a zero balance.
    used_today: float | None = None


@dataclass(frozen=True, slots=True)
class ActionRequest:
    bot_id: UUID
    run_id: UUID | None
    action_class: ActionClass
    scope_id: str
    device_id: UUID | None = None
    amount: Amount | None = None
    tainted_by: tuple[RefId, ...] = ()
    irreversible: bool = False
    within_quota: bool = True
    read_roots: tuple[tuple[str, bool], ...] = ()
    # Resolved by trusted tools, never taken from model arguments.
    action: str | None = None


@dataclass(frozen=True, slots=True)
class Decision:
    result: Verdict
    reason: str
    rule: int | None = None


@lru_cache(maxsize=256)
def _parse(value: str) -> Policy:
    # Cache parsed values only. The caller always looks up the live bot, so a
    # changed policy takes effect without a cross-process invalidation window.
    return Policy.model_validate_json(value)


def _quiet(now: datetime, hours: tuple[str, str]) -> bool:
    start, end = hours
    current = now.astimezone(UTC).strftime("%H:%M")
    return start <= current < end if start < end else current >= start or current < end


def evaluate(bot: Bot, action: ActionRequest, now: datetime) -> Decision:
    """Resolve the most specific rule, then only tighten its verdict."""
    if bot.id != action.bot_id or bot.status != "active":
        return Decision("deny", "inactive")
    category = action.action_class
    if action.action is not None and RESEARCH_ACTIONS.get(action.action) != category:
        return Decision("deny", "invalid_mode")
    if category == "device.share":
        return Decision("deny", "user_only")
    try:
        mode = _parse(json.dumps(bot.permission_mode, sort_keys=True, allow_nan=False))
    except (TypeError, ValueError):
        return Decision("deny", "invalid_mode")
    if action.read_roots and category == "read":
        # A subtree query may return records from a more restrictive child.
        # Checking each rule boundary is sufficient: within a boundary policy
        # is constant. User-root reads do not include private projects.
        scopes = {root for root, _ in action.read_roots}
        scopes.update(
            rule.scope
            for rule in mode.rules
            if rule.action_class == "read"
            and rule.scope
            and rule.device is None
            and any(
                below and rule.scope.startswith(root + "/") for root, below in action.read_roots
            )
        )
        return max(
            (
                _evaluate(bot, replace(action, scope_id=scope, read_roots=()), now, mode)
                for scope in sorted(scopes)
            ),
            key=lambda result: _PRIORITY[result.result],
        )
    return _evaluate(bot, action, now, mode)


def _evaluate(bot: Bot, action: ActionRequest, now: datetime, mode: Policy) -> Decision:
    category = action.action_class
    winner = None
    best = None
    for index, rule in enumerate(mode.rules):
        if rule.action_class != category or rule.device not in (None, action.device_id):
            continue
        if rule.action is not None and rule.action != action.action:
            continue
        scope = rule.scope
        if scope and scope != action.scope_id and not action.scope_id.startswith(scope + "/"):
            continue
        rank = (
            rule.device is not None,
            bool(scope),
            len(scope or ""),
            rule.action is not None,
            _PRIORITY[rule.decision],
        )
        if best is None or rank > best:
            winner, best = index, rank
    selected = mode.rules[winner] if winner is not None else None
    reason = "preset"
    verdict: Verdict = "allow"
    if category == "device.admin" and selected is None:
        # Administrator rights are the owner's to give, one bot and device at a time. No preset
        # includes them, not even full trust: the owner is asked, as a phone does (0011 §1.4).
        verdict, reason = "ask", "admin_unset"
    elif selected:
        verdict, reason = selected.decision, "rule"
    elif mode.preset == "ask_every_time" or (
        mode.preset not in ("autopilot_within_limits", "full_trust") and category in ASK
    ):
        verdict = "ask"
    if verdict == "deny":
        return Decision("deny", reason, winner)

    amount = action.amount
    if not action.within_quota:
        return Decision("deny", "quota", winner)
    if amount is not None and (
        not 0 <= amount.amount < float("inf")
        or (amount.used_today is not None and not 0 <= amount.used_today < float("inf"))
    ):
        return Decision("deny", "quota", winner)
    limits = mode.limits
    if limits:
        if action.device_id and action.device_id not in limits.allowed_devices:
            return Decision("deny", "device_limit", winner)
        if amount is not None:
            maximum = limits.usd_per_day if amount.unit == "usd" else limits.gpu_hours_per_day
            if amount.used_today is None or amount.used_today + amount.amount > maximum:
                return Decision("deny", "quota", winner)
        if category == "external.send" and _quiet(now, limits.quiet_hours):
            return Decision("deny", "quiet", winner)
    if selected and selected.limit:
        limit = selected.limit
        if amount is None or amount.unit != limit.unit:
            return Decision("deny", "quota", winner)
        used = amount.used_today if limit.per == "day" else 0.0
        if used is None or used + amount.amount > limit.amount:
            return Decision("deny", "quota", winner)
    if (
        category == "external.send"
        and bot.night_policy == "quiet"
        and _quiet(now, ("22:00", "08:00"))
    ):
        return Decision("deny", "quiet", winner)
    # Even a winning class-wide allow or an autopilot preset cannot release this lock.
    if action.action in LOCKED_ACTIONS:
        return Decision("ask", "locked_action", winner)
    if mode.preset == "full_trust" and selected is None and verdict != "ask":
        # The owner chose not to be asked about anything (0011 §1.3). Their own rules, the
        # limits above and the locked research actions still hold.
        return Decision("allow", "full_trust")
    if action.tainted_by and category in HIGH_RISK:
        return Decision("ask", "tainted", winner)
    if action.irreversible or category == "delete":
        return Decision("ask", "irreversible", winner)
    if category in {"job.launch", "spend"} and amount is None:
        return Decision("ask", "unknown_cost", winner)
    return Decision(verdict, reason, winner)


class PermissionEngine:
    def __init__(self, bots: BotStore, events: EventLog, clock: Clock) -> None:
        self._bots = bots
        self._events = events
        self._clock = clock

    async def decide(
        self, ctx: TenantContext, action: ActionRequest, *, version: int | None = None
    ) -> Decision:
        bot = await self._bots.get(ctx, action.bot_id)
        if bot is None:
            return Decision("deny", "unavailable")
        decision = evaluate(bot, action, self._clock.now())
        if version is not None and version != bot.version:
            decision = Decision("deny", "changed")
        await self._events.append(
            ctx,
            EventDraft(
                Owner.user(ctx.user_id),
                EventActor("bot", action.bot_id, "internal"),
                "permission.decided",
                {
                    "bot_id": str(action.bot_id),
                    "category": action.action_class,
                    "rule": decision.reason,
                    "rule_index": decision.rule,
                    "tainted": bool(action.tainted_by),
                    "result": {"allow": "allowed", "deny": "denied", "ask": "pending"}[
                        decision.result
                    ],
                },
            ),
        )
        return decision
