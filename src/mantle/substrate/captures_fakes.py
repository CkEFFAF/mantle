"""In-memory capture store with the same behaviour as ``PostgresCaptureStore``."""

from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .captures_protocol import (
    CAPTURE_TTL_DAYS,
    Capture,
    CaptureConflict,
    CaptureKind,
    CaptureNotFound,
    CaptureState,
    Decider,
    InvalidCapture,
    RouteRule,
    check_capture,
    check_rule,
)


def _seen(capture: Capture, now: datetime) -> Capture:
    if capture.state == "pending" and capture.expires_at is not None and capture.expires_at <= now:
        return replace(capture, state="expired")
    return capture


class InMemoryCaptureStore:
    def __init__(self) -> None:
        self._captures: dict[tuple[UUID, UUID], Capture] = {}
        self._rules: dict[tuple[UUID, UUID], RouteRule] = {}

    async def captures(
        self,
        ctx: TenantContext,
        now: datetime,
        *,
        states: tuple[CaptureState, ...] = ("pending",),
        kinds: tuple[CaptureKind, ...] = (),
        bot_id: UUID | None = None,
        limit: int = 200,
    ) -> list[Capture]:
        found = [
            seen
            for (owner, _), capture in self._captures.items()
            if owner == ctx.user_id
            and (seen := _seen(capture, now)).state in states
            and (not kinds or seen.kind in kinds)
            and (bot_id is None or seen.bot_id == bot_id)
        ]
        found.sort(key=lambda c: (c.created_at or now, c.id), reverse=True)
        return found[: max(1, min(limit, 500))]

    async def get_capture(self, ctx: TenantContext, capture_id: UUID, now: datetime) -> Capture:
        found = self._captures.get((ctx.user_id, capture_id))
        if found is None:
            raise CaptureNotFound
        return _seen(found, now)

    async def add_capture(self, ctx: TenantContext, capture: Capture, now: datetime) -> Capture:
        check_capture(capture)
        for key, other in list(self._captures.items()):
            if (
                key[0] == ctx.user_id
                and other.state == "pending"
                and other.dedupe_key == capture.dedupe_key
            ):
                if _seen(other, now).state == "pending":
                    return other
                self._captures[key] = replace(other, state="expired", version=other.version + 1)
        if (ctx.user_id, capture.id) in self._captures:
            raise CaptureConflict(1)
        stored = replace(
            capture,
            version=1,
            created_at=now,
            expires_at=capture.expires_at or now + timedelta(days=CAPTURE_TTL_DAYS),
        )
        self._captures[(ctx.user_id, capture.id)] = stored
        return stored

    async def decide(
        self,
        ctx: TenantContext,
        capture_id: UUID,
        state: CaptureState,
        now: datetime,
        *,
        expected: int,
        decided_by: Decider = "user",
        proposal: JsonObject | None = None,
        result: JsonObject | None = None,
    ) -> Capture:
        key = (ctx.user_id, capture_id)
        current = self._captures.get(key)
        if current is None:
            raise CaptureNotFound
        if current.version != expected:
            raise CaptureConflict(current.version, _seen(current, now).state)
        reopen = state == "pending"
        changed = replace(
            current,
            state=state,
            decided_by=None if reopen else decided_by,
            decided_at=None if reopen else now,
            proposal=current.proposal if proposal is None else proposal,
            result=None if reopen else result,
            version=current.version + 1,
        )
        self._captures[key] = changed
        return changed

    async def pending_count(self, ctx: TenantContext, now: datetime) -> int:
        return len(await self.captures(ctx, now, limit=500))

    async def rules(self, ctx: TenantContext) -> list[RouteRule]:
        found = [rule for (owner, _), rule in self._rules.items() if owner == ctx.user_id]
        found.sort(
            key=lambda r: (
                r.builtin is None,
                r.builtin or "",
                r.created_at.timestamp() if r.created_at else 0.0,
                str(r.id),
            )
        )
        return found

    async def save_rule(
        self, ctx: TenantContext, rule: RouteRule, now: datetime, *, expected: int | None = None
    ) -> RouteRule:
        check_rule(rule)
        key = (ctx.user_id, rule.id)
        current = self._rules.get(key)
        if expected is None:
            if current is not None or (
                rule.builtin is not None
                and any(
                    owner == ctx.user_id and other.builtin == rule.builtin
                    for (owner, _), other in self._rules.items()
                )
            ):
                raise CaptureConflict(1)
            stored = replace(rule, version=1, created_at=now, hits=0, last_hit_at=None)
        else:
            if current is None:
                raise CaptureNotFound
            if current.version != expected:
                raise CaptureConflict(current.version)
            if current.builtin != rule.builtin:
                raise InvalidCapture("builtin")
            stored = replace(
                rule,
                version=expected + 1,
                created_at=current.created_at,
                hits=current.hits,
                last_hit_at=current.last_hit_at,
            )
        self._rules[key] = stored
        return stored

    async def delete_rule(
        self, ctx: TenantContext, rule_id: UUID, *, expected: int | None = None
    ) -> None:
        current = self._rules.get((ctx.user_id, rule_id))
        if current is None:
            raise CaptureNotFound
        if current.builtin is not None:
            raise InvalidCapture("builtin")
        if expected is not None and current.version != expected:
            raise CaptureConflict(current.version)
        del self._rules[(ctx.user_id, rule_id)]

    async def hit_rule(self, ctx: TenantContext, rule_id: UUID, now: datetime) -> None:
        key = (ctx.user_id, rule_id)
        current = self._rules.get(key)
        if current is None:
            raise CaptureNotFound
        self._rules[key] = replace(current, hits=current.hits + 1, last_hit_at=now)
