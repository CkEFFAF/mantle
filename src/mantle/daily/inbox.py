"""Daily inbox: submit, route, accept, dismiss and undo bot captures (m34 §2.1, §4.1; 0010 §4).

Accepting claims the capture first (pending → accepted at the version the user read), then writes
the target object, then records the result. If the write fails the claim is released, so a
capture is never marked accepted without its object, and two clicks never write twice.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Literal, cast
from uuid import UUID
from zoneinfo import ZoneInfo

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import origin
from mantle.substrate.captures_protocol import (
    AUTO_KINDS,
    BUILTIN_RULES,
    Capture,
    CaptureConflict,
    CaptureKind,
    CaptureNotFound,
    CaptureState,
    CaptureStore,
    InvalidCapture,
    RouteRule,
    RuleMatch,
)
from mantle.substrate.collections_protocol import CollectionNotFound, InvalidCollection, RowSource
from mantle.substrate.daily_protocol import (
    EVENT_KINDS,
    Event,
    EventKind,
    PlannerNotFound,
    PlannerStore,
    Source,
    Todo,
)
from mantle.substrate.memory_protocol import MEMORY_KINDS, MemoryDraft, MemoryKind, MemoryStore

from .collections import Vault

type Outcome = Literal["pending", "accepted", "ignored"]

_BUILTIN_DEFAULTS: dict[str, RuleMatch] = {
    "explicit_note": RuleMatch(source_kind="conversation"),
    "calendar_invite": RuleMatch(kind="event"),
    "learning_result": RuleMatch(kind="goal_progress", source_kind="workspace"),
}
_SUGGEST_AFTER = 3


@dataclass(frozen=True, slots=True)
class Submitted:
    outcome: Outcome
    capture: Capture | None
    rule_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class Decided:
    capture: Capture
    suggest_rule: bool = False


def _str(proposal: JsonObject, key: str, limit: int, *, required: bool = False) -> str | None:
    value = proposal.get(key)
    if value is None or value == "":
        if required:
            raise InvalidCapture(key)
        return None
    if not isinstance(value, str) or len(value.strip()) > limit or not value.strip():
        raise InvalidCapture(key)
    return value.strip()


def _uuid(proposal: JsonObject, key: str, *, required: bool = False) -> str | None:
    text = _str(proposal, key, 36, required=required)
    if text is None:
        return None
    try:
        return str(UUID(text))
    except ValueError:
        raise InvalidCapture(key) from None


def _when(value: str, zone: str) -> tuple[datetime, Literal["date", "datetime"]]:
    """An ISO date (due by the end of that day) or datetime (naive means the user's zone)."""
    tz = ZoneInfo(zone)
    try:
        if len(value) == 10:
            return datetime.combine(date.fromisoformat(value), time(23, 59), tz), "date"
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise InvalidCapture("due") from None
    return (moment if moment.tzinfo else moment.replace(tzinfo=tz)), "datetime"


def normalize(kind: CaptureKind, proposal: JsonObject) -> JsonObject:
    """Check a proposal against its kind (m34 §2.1.1) and keep only the known fields."""
    out: JsonObject = {}
    if kind == "todo":
        out["title"] = _str(proposal, "title", 200, required=True)
        due = _str(proposal, "due", 40)
        if due is not None:
            _when(due, "UTC")
            out["due"] = due
        priority = proposal.get("priority", 2)
        if not isinstance(priority, int) or isinstance(priority, bool) or not 1 <= priority <= 3:
            raise InvalidCapture("priority")
        out["priority"] = priority
        if (goal := _uuid(proposal, "goal_id")) is not None:
            out["goal_id"] = goal
    elif kind == "event":
        out["title"] = _str(proposal, "title", 200, required=True)
        start = _str(proposal, "start", 40, required=True)
        assert start is not None
        _when(start, "UTC")
        out["start"] = start
        if (end := _str(proposal, "end", 40)) is not None:
            _when(end, "UTC")
            out["end"] = end
        out["all_day"] = bool(proposal.get("all_day", False))
        if (location := _str(proposal, "location", 200)) is not None:
            out["location"] = location
        event_kind = proposal.get("kind", "meet")
        if event_kind not in EVENT_KINDS:
            raise InvalidCapture("kind")
        out["kind"] = event_kind
        reminders = proposal.get("remind_minutes", [10])
        if (
            not isinstance(reminders, list)
            or len(reminders) > 4
            or any(not isinstance(m, int) or not 0 <= m <= 40320 for m in reminders)
        ):
            raise InvalidCapture("remind_minutes")
        out["remind_minutes"] = list(reminders)
        out["invite"] = bool(proposal.get("invite", False))
    elif kind == "goal_progress":
        out["goal_id"] = _uuid(proposal, "goal_id", required=True)
        milestone = _uuid(proposal, "milestone_id")
        result = _uuid(proposal, "key_result_id")
        if (milestone is None) == (result is None):
            raise InvalidCapture("milestone_id")
        if milestone is not None:
            out["milestone_id"] = milestone
        if result is not None:
            out["key_result_id"] = result
        delta = proposal.get("delta")
        if not isinstance(delta, (int, float)) or isinstance(delta, bool) or delta == 0:
            raise InvalidCapture("delta")
        if milestone is not None and not -1 <= delta <= 1:
            raise InvalidCapture("delta")
        out["delta"] = delta
        out["note"] = _str(proposal, "note", 300) or ""
    elif kind == "row":
        collection = _str(proposal, "collection", 40, required=True)
        out["collection"] = collection
        values = proposal.get("values")
        if not isinstance(values, dict) or not 1 <= len(values) <= 40:
            raise InvalidCapture("values")
        out["values"] = dict(values)
    else:
        out["text"] = _str(proposal, "text", 500, required=True)
        memory_kind = proposal.get("kind", "fact")
        if memory_kind == "knowledge" or memory_kind not in MEMORY_KINDS:
            raise InvalidCapture("kind")
        out["kind"] = memory_kind
        if (scope := _str(proposal, "scope_id", 1024)) is not None:
            out["scope_id"] = scope
    return out


class Inbox:
    def __init__(
        self,
        captures: CaptureStore,
        planner: PlannerStore,
        memory: MemoryStore | None,
        ids: Callable[[], UUID],
        now: Callable[[], datetime],
        zone_of: Callable[[TenantContext], Awaitable[str]] | None = None,
        vault: Vault | None = None,
        daily_member: Callable[[TenantContext, UUID], Awaitable[bool]] | None = None,
    ) -> None:
        self.captures, self.planner, self.memory, self.vault = captures, planner, memory, vault
        self._ids, self._now, self._zone_of = ids, now, zone_of
        self._daily_member = daily_member

    async def _eligible(self, ctx: TenantContext, bot_id: UUID | None) -> bool:
        return bot_id is None or (
            self._daily_member is not None and await self._daily_member(ctx, bot_id)
        )

    async def save_rule(
        self,
        ctx: TenantContext,
        rule: RouteRule,
        *,
        expected: int | None = None,
        disable_only: bool = False,
    ) -> RouteRule:
        """Named rules require current membership. Owners can still disable an orphaned rule."""
        if (not disable_only or expected is None or rule.enabled) and not await self._eligible(
            ctx, rule.match.bot_id
        ):
            raise CaptureNotFound
        return await self.captures.save_rule(ctx, rule, self._now(), expected=expected)

    def now(self) -> datetime:
        return self._now()

    def new_id(self) -> UUID:
        return self._ids()

    async def zone(self, ctx: TenantContext) -> str:
        """The account's time zone; naive times in bot proposals are read in it."""
        return await self._zone_of(ctx) if self._zone_of is not None else "UTC"

    async def rules(self, ctx: TenantContext) -> list[RouteRule]:
        """The account's rules, creating the built-in ones on first use."""
        found = await self.captures.rules(ctx)
        have = {rule.builtin for rule in found}
        missing = [key for key in BUILTIN_RULES if key not in have]
        for key in missing:
            rule = RouteRule(self._ids(), _BUILTIN_DEFAULTS[key], "auto_accept", builtin=key)
            try:
                await self.captures.save_rule(ctx, rule, self._now())
            except CaptureConflict:
                continue  # Created concurrently.
        return await self.captures.rules(ctx) if missing else found

    @staticmethod
    def _builtin_applies(rule: RouteRule, capture: Capture) -> bool:
        if capture.trust != "internal" or not rule.match.covers(capture):
            return False
        if rule.builtin == "explicit_note":
            return capture.explicit
        if rule.builtin == "calendar_invite":
            return bool(capture.proposal.get("invite"))
        return rule.builtin == "learning_result"

    async def submit(self, ctx: TenantContext, draft: Capture) -> Submitted:
        """Route a new capture: ignore it, accept it under an allowed rule, or keep it pending."""
        capture = replace(draft, proposal=normalize(draft.kind, draft.proposal), state="pending")
        chosen: RouteRule | None = None
        for rule in await self.rules(ctx):
            if not rule.enabled:
                continue
            if rule.builtin is not None:
                if self._builtin_applies(rule, capture):
                    chosen = rule
                    break
            elif rule.match.covers(capture):
                chosen = rule
                break
        now = self._now()
        if chosen is not None and not await self._eligible(ctx, capture.bot_id):
            # A saved rule cannot bypass a later workspace removal, even if it matches all bots.
            chosen = None
        if chosen is not None and chosen.action == "ignore":
            await self.captures.hit_rule(ctx, chosen.id, now)
            return Submitted("ignored", None, chosen.id)
        stored = await self.captures.add_capture(ctx, capture, now)
        if stored.id != capture.id or chosen is None or chosen.action != "auto_accept":
            return Submitted("pending", stored, chosen.id if chosen else None)
        allowed = chosen.builtin is not None or (
            capture.kind in AUTO_KINDS and capture.trust == "internal"
        )
        if not allowed:
            return Submitted("pending", stored, chosen.id)
        await self.captures.hit_rule(ctx, chosen.id, now)
        zone = await self.zone(ctx)
        decided = await self._accept(ctx, stored, stored.version, None, zone, "rule")
        return Submitted("accepted", decided, chosen.id)

    async def accept(
        self,
        ctx: TenantContext,
        capture_id: UUID,
        expected: int,
        *,
        proposal: JsonObject | None = None,
        zone: str = "UTC",
    ) -> Decided:
        capture = await self.captures.get_capture(ctx, capture_id, self._now())
        if capture.state != "pending":
            raise CaptureConflict(capture.version, capture.state)
        decided = await self._accept(ctx, capture, expected, proposal, zone, "user")
        return Decided(decided, await self._suggest(ctx, decided))

    async def _accept(
        self,
        ctx: TenantContext,
        capture: Capture,
        expected: int,
        override: JsonObject | None,
        zone: str,
        by: Literal["user", "rule"],
    ) -> Capture:
        proposal = normalize(capture.kind, override) if override is not None else capture.proposal
        edited = override is not None and proposal != capture.proposal
        state: CaptureState = "edited" if edited else "accepted"
        now = self._now()
        # Claim the version first, but never persist a proposed edit that the target rejects.
        claimed = await self.captures.decide(
            ctx, capture.id, state, now, expected=expected, decided_by=by
        )
        try:
            result = await self._write(ctx, replace(capture, proposal=proposal), zone)
        except BaseException:
            await self.captures.decide(ctx, capture.id, "pending", now, expected=claimed.version)
            raise
        return await self.captures.decide(
            ctx,
            capture.id,
            state,
            now,
            expected=claimed.version,
            decided_by=by,
            proposal=proposal,
            result=result,
        )

    async def _write(self, ctx: TenantContext, capture: Capture, zone: str) -> JsonObject:
        p, now = capture.proposal, self._now()
        source = Source("capture", capture.bot_id, capture.text[:200])
        if capture.kind == "todo":
            due_at, due_kind = (None, "none")
            if isinstance(p.get("due"), str):
                due_at, due_kind = _when(cast(str, p["due"]), zone)
            goal = UUID(cast(str, p["goal_id"])) if p.get("goal_id") else None
            todo = Todo(
                self._ids(),
                cast(str, p["title"]),
                due_at,
                cast(Literal["none", "date", "datetime"], due_kind),
                cast(int, p.get("priority", 2)),
                goal,
                source=source,
            )
            made = await self.planner.save_todo(ctx, todo, now)
            return {"kind": "todo", "id": str(made.id)}
        if capture.kind == "event":
            start, _ = _when(cast(str, p["start"]), zone)
            end = _when(cast(str, p["end"]), zone)[0] if isinstance(p.get("end"), str) else None
            event = Event(
                self._ids(),
                cast(str, p["title"]),
                start,
                end,
                bool(p.get("all_day")),
                cast(EventKind, p.get("kind", "meet")),
                cast(str | None, p.get("location")),
                tuple(cast(list[int], p.get("remind_minutes", [10]))),
                source,
            )
            made_event = await self.planner.save_event(ctx, event, now)
            return {"kind": "event", "id": str(made_event.id)}
        if capture.kind == "goal_progress":
            return await self._progress(ctx, p, now)
        if capture.kind == "row":
            return await self._row(ctx, capture)
        if self.memory is None:
            raise InvalidCapture("memory")
        scope = cast(str | None, p.get("scope_id")) or f"user:{ctx.user_id}"
        if scope != f"user:{ctx.user_id}" and not scope.startswith(f"user:{ctx.user_id}/"):
            raise InvalidCapture("scope_id")
        item = await self.memory.remember(
            ctx,
            MemoryDraft(
                self._ids(),
                scope,
                cast(MemoryKind, p.get("kind", "fact")),
                cast(str, p["text"]),
                trust=capture.trust,
                provenance=origin("user", f"capture:{capture.id}", bot_id=capture.bot_id),
            ),
            now,
        )
        return {"kind": "memory", "id": str(item.id), "version": item.version}

    async def _row(self, ctx: TenantContext, capture: Capture) -> JsonObject:
        """A collection row; private fields are never taken from a capture (m34 §4.2.3)."""
        if self.vault is None:
            raise InvalidCapture("collection")
        wanted = cast(str, capture.proposal["collection"])
        found = next(
            (
                c
                for c in await self.vault.store.collections(ctx)
                if c.key == wanted or str(c.id) == wanted
            ),
            None,
        )
        if found is None:
            raise CollectionNotFound
        values = cast(JsonObject, capture.proposal["values"])
        if any((f := found.field(k)) is not None and f.private for k in values):
            raise InvalidCapture("private")
        try:
            row = await self.vault.add_row(
                ctx,
                found.id,
                values,
                source=RowSource("capture", str(capture.id), capture.source.label),
                actor="capture",
            )
        except InvalidCollection:
            raise InvalidCapture("values") from None
        return {"kind": "row", "id": str(row.id), "collection_id": str(found.id)}

    async def _progress(self, ctx: TenantContext, p: JsonObject, now: datetime) -> JsonObject:
        goal_id = UUID(cast(str, p["goal_id"]))
        goal = next((g for g in await self.planner.goals(ctx) if g.id == goal_id), None)
        if goal is None:
            raise PlannerNotFound
        delta = cast(float, p["delta"])
        if p.get("milestone_id"):
            stone_id = UUID(cast(str, p["milestone_id"]))
            stone = next((m for m in goal.milestones if m.id == stone_id), None)
            if stone is None:
                raise PlannerNotFound
            progress = round(min(1.0, max(0.0, stone.progress + delta)), 4)
            saved = await self.planner.save_milestone(
                ctx, replace(stone, progress=progress), expected=stone.version
            )
            return {
                "kind": "milestone",
                "id": str(saved.id),
                "goal_id": str(goal_id),
                "before": stone.progress,
                "after": saved.progress,
            }
        result_id = UUID(cast(str, p["key_result_id"]))
        found = next((r for r in goal.key_results if r.id == result_id), None)
        if found is None:
            raise PlannerNotFound
        try:
            current = max(Decimal(0), found.current + Decimal(str(delta)))
        except InvalidOperation:
            raise InvalidCapture("delta") from None
        saved_result = await self.planner.save_key_result(
            ctx, replace(found, current=current), expected=found.version
        )
        return {
            "kind": "key_result",
            "id": str(saved_result.id),
            "goal_id": str(goal_id),
            "before": str(found.current),
            "after": str(saved_result.current),
        }

    async def _suggest(self, ctx: TenantContext, capture: Capture) -> bool:
        """Three accepts in a row of one bot's captures of one kind → offer a rule (§4.1.4)."""
        if capture.bot_id is None or capture.kind not in AUTO_KINDS or capture.trust != "internal":
            return False
        if not await self._eligible(ctx, capture.bot_id):
            return False
        recent = await self.captures.captures(
            ctx,
            self._now(),
            states=("accepted", "edited", "dismissed"),
            kinds=(capture.kind,),
            bot_id=capture.bot_id,
            limit=_SUGGEST_AFTER,
        )
        if len(recent) < _SUGGEST_AFTER or any(
            c.state == "dismissed" or c.decided_by != "user" for c in recent
        ):
            return False
        return not any(
            rule.builtin is None and rule.match.covers(capture) for rule in await self.rules(ctx)
        )

    async def dismiss(
        self, ctx: TenantContext, capture_id: UUID, expected: int, *, ignore_similar: bool = False
    ) -> Capture:
        capture = await self.captures.get_capture(ctx, capture_id, self._now())
        if capture.state != "pending":
            raise CaptureConflict(capture.version, capture.state)
        if ignore_similar and not await self._eligible(ctx, capture.bot_id):
            raise CaptureNotFound
        decided = await self.captures.decide(
            ctx, capture_id, "dismissed", self._now(), expected=expected
        )
        if ignore_similar:
            match = RuleMatch(capture.kind, capture.bot_id, capture.source.kind)
            if not any(r.builtin is None and r.match == match for r in await self.rules(ctx)):
                await self.captures.save_rule(
                    ctx, RouteRule(self._ids(), match, "ignore"), self._now()
                )
        return decided

    async def undo(self, ctx: TenantContext, capture_id: UUID, expected: int) -> Capture:
        """Take back an accepted capture: remove or revert what it wrote, then mark it dismissed."""
        capture = await self.captures.get_capture(ctx, capture_id, self._now())
        if capture.state not in ("accepted", "edited") or not capture.result:
            raise CaptureConflict(capture.version, capture.state)
        if capture.version != expected:
            raise CaptureConflict(capture.version, capture.state)
        result = capture.result
        target = UUID(cast(str, result["id"]))
        try:
            if result["kind"] == "todo":
                await self.planner.delete_todo(ctx, target)
            elif result["kind"] == "event":
                await self.planner.delete_event(ctx, target)
            elif result["kind"] == "row" and self.vault is not None:
                await self.vault.store.delete_row(ctx, target)
            elif result["kind"] == "memory" and self.memory is not None:
                await self.memory.retract(ctx, target, self._now())
            elif result["kind"] in ("milestone", "key_result"):
                await self._revert(ctx, result)
        except (PlannerNotFound, CollectionNotFound):
            pass  # Already gone: undoing only needs the capture marked.
        return await self.captures.decide(
            ctx,
            capture_id,
            "dismissed",
            self._now(),
            expected=expected,
            result={**result, "undone": True},
        )

    async def _revert(self, ctx: TenantContext, result: JsonObject) -> None:
        goal_id = UUID(cast(str, result["goal_id"]))
        goal = next((g for g in await self.planner.goals(ctx) if g.id == goal_id), None)
        if goal is None:
            return
        target = UUID(cast(str, result["id"]))
        if result["kind"] == "milestone":
            for stone in goal.milestones:
                if stone.id == target:
                    await self.planner.save_milestone(
                        ctx,
                        replace(stone, progress=float(cast(float, result["before"]))),
                        expected=stone.version,
                    )
            return
        for found in goal.key_results:
            if found.id == target:
                await self.planner.save_key_result(
                    ctx,
                    replace(found, current=Decimal(cast(str, result["before"]))),
                    expected=found.version,
                )
