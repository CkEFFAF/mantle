"""One transaction per occurrence, whether requested, scheduled or replayed."""

import hashlib
import hmac
import secrets
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_protocol import BotStore
from mantle.substrate.events_protocol import Event
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.tasks_protocol import TaskDraft, TaskNotFound, TaskStore
from mantle.substrate.triggers_protocol import (
    Fire,
    HookLimited,
    Outcome,
    Trigger,
    TriggerConflict,
    TriggerMissing,
    TriggerStore,
)
from mantle.substrate.workspaces_protocol import WorkspaceStore

from .conditions import event_context, matches
from .models import TriggerChanges, TriggerDefinition, TriggerSpec, TriggerTemplate
from .schedule import calendar


def _digest(key: bytes, trigger: UUID, secret: str) -> bytes:
    return hmac.digest(key, b"mantle:hooks:v1:" + trigger.bytes + secret.encode(), "sha256")


def authenticate_hook(ring: KeyRing, trigger: UUID, secret: str, expected: bytes | None) -> bool:
    equal = False
    for key in ring.keys_by_id().values():
        equal |= hmac.compare_digest(
            _digest(key.get_secret_value(), trigger, secret), expected or bytes(32)
        )
    return equal and expected is not None


def _result(item: Trigger, outcome: Outcome, now: datetime) -> Trigger:
    failures = item.failure_streak
    if outcome == "failed":
        failures += 1
    elif outcome == "done":
        failures = 0
    disabled = failures >= 5 and item.enabled
    return replace(
        item,
        last_result=outcome,
        failure_streak=failures,
        enabled=item.enabled and not disabled,
        version=item.version + int(disabled),
        next_fire_at=None if disabled else item.next_fire_at,
        updated_at=now,
    )


class TriggerEngine:
    def __init__(
        self,
        store: TriggerStore,
        tasks: TaskStore,
        bots: BotStore,
        clock: Clock,
        ids: IdSource,
        *,
        keys: KeyRing | None = None,
        workspaces: WorkspaceStore | None = None,
    ) -> None:
        self.store = store
        self.tasks = tasks
        self.bots = bots
        self.clock = clock
        self.ids = ids
        self.keys = keys
        self.workspaces = workspaces

    async def create(
        self, ctx: TenantContext, definition: TriggerDefinition, *, work: UnitOfWork | None = None
    ) -> tuple[Trigger, str | None]:
        key = self.ids()
        now = self.clock.now()
        secret = None
        digest = None
        if definition.kind == "webhook":
            if self.keys is None:
                raise TriggerConflict
            secret = "mtl_hook_" + secrets.token_urlsafe(32)
            digest = _digest(self.keys.active.get_secret_value(), key, secret)
        due = definition.spec.due(now)
        item = Trigger(
            key,
            definition.bot_id,
            definition.name,
            definition.kind,
            definition.spec.model_dump(mode="json", exclude_unset=True),
            definition.task_template.model_dump(mode="json"),
            definition.enabled,
            due if definition.enabled else None,
            now,
            now,
            now,
            webhook_secret_hash=digest,
        )
        async with self.store.unit(ctx, work) as unit:
            if await self.bots.get(ctx, item.bot_id, work=unit) is None:
                raise TriggerMissing
            await self.store.create(ctx, item, unit)
        return item, secret

    async def fetch(self, ctx: TenantContext, key: UUID, work: UnitOfWork | None = None) -> Trigger:
        item = await self.store.get(ctx, key, work=work)
        if not item:
            raise TriggerMissing
        return item

    async def change(
        self, ctx: TenantContext, key: UUID, patch: TriggerChanges, *, delete: bool = False
    ) -> Trigger:
        async with self.store.unit(ctx) as unit:
            item = await self.fetch(ctx, key, unit)
            if item.version != patch.version:
                raise TriggerConflict
            if not delete and not patch.model_dump(exclude_none=True, exclude={"version"}):
                raise ValueError("No changes")
            now = self.clock.now()
            spec = patch.spec or TriggerSpec.model_validate(item.spec)
            spec.validate_for(item.kind)
            if patch.name and "\x00" in patch.name:
                raise ValueError("Invalid name")
            enabled = not delete and (item.enabled if patch.enabled is None else patch.enabled)
            rearm = (
                enabled != item.enabled or patch.spec is not None or patch.task_template is not None
            )
            next_at = spec.due(now) if rearm else item.next_fire_at
            updated = replace(
                item,
                enabled=enabled,
                name=patch.name or item.name,
                task_template=patch.task_template.model_dump(mode="json")
                if patch.task_template
                else item.task_template,
                spec=spec.model_dump(mode="json", exclude_unset=True),
                version=item.version + 1,
                updated_at=now,
                armed_at=now if rearm else item.armed_at,
                next_fire_at=next_at if enabled else None,
                failure_streak=0 if rearm and enabled else item.failure_streak,
                deleted_at=now if delete else None,
                webhook_secret_hash=None if delete else item.webhook_secret_hash,
            )
            event = (
                "trigger.deleted"
                if delete
                else "trigger.disabled"
                if not enabled
                else "trigger.updated"
            )
            await self.store.save(ctx, updated, unit, event=event)
            return updated

    async def fire(
        self, ctx: TenantContext, key: UUID, token: UUID, *, work: UnitOfWork | None = None
    ) -> Fire:
        async with self.store.unit(ctx, work) as unit:
            item = await self.fetch(ctx, key, unit)
            if not item.enabled:
                raise TriggerConflict
            return await self._issue(ctx, item, unit, f"manual:{token}", {"source": "manual"})

    async def webhook(
        self, ctx: TenantContext, key: UUID, secret: str, payload: JsonObject, token: str
    ) -> Fire:
        async with self.store.unit(ctx) as unit:
            item = await self.fetch(ctx, key, unit)
            if not (
                item.enabled
                and item.kind == "webhook"
                and self.keys
                and authenticate_hook(self.keys, key, secret, item.webhook_secret_hash)
            ):
                raise TriggerMissing
            now = self.clock.now()
            recent = tuple(t for t in item.hook_hits if t > now - timedelta(minutes=1))
            if len(recent) >= 60:
                raise HookLimited
            item = replace(item, hook_hits=(*recent, now))
            await self.store.save(ctx, item, unit)
            nonce = hashlib.sha256(token.encode()).hexdigest()
            return await self._issue(
                ctx, item, unit, "hook:" + nonce, {"source": "webhook", "payload": payload}
            )

    async def _issue(
        self,
        ctx: TenantContext,
        item: Trigger,
        unit: UnitOfWork,
        token: str,
        context: JsonObject,
        *,
        outcome: Outcome = "queued",
    ) -> Fire:
        if not await self.store.owner_active(ctx, unit):
            if token.startswith(("manual:", "hook:")):
                raise TriggerMissing
            outcome = "skipped"
        previous = await self.store.previous(ctx, item.id, token, unit)
        if previous:
            if token.startswith("slot:"):
                await self.store.save(ctx, item, unit)
            return previous
        now = self.clock.now()
        task_id = None
        # Trigger targets have no explicit domain. An event's source or a hook payload
        # cannot select a less restrictive workspace. Persist a skipped receipt so a
        # resume does not replay old scheduled slots, events or webhook deliveries.
        if (
            outcome != "skipped"
            and not token.startswith("manual:")
            and self.workspaces is not None
            and not await self.workspaces.automation_allowed(ctx, item.bot_id, now, work=unit)
        ):
            outcome = "skipped"
        if outcome == "queued":
            bot = await self.bots.get(ctx, item.bot_id, work=unit)
            if bot is None or bot.status != "active":
                outcome = "failed"
            else:
                template = TriggerTemplate.model_validate(item.task_template)
                draft = TaskDraft(
                    self.ids(),
                    item.bot_id,
                    template.title,
                    {
                        "kind": "trigger",
                        "source": "trigger",
                        "generation": item.version,
                        "bot_version": bot.version,
                        "id": str(item.id),
                        "trust": "untrusted",
                    },
                    description=template.description,
                    priority=template.priority,
                    scope_id=bot.scope_id,
                    conversation_id=template.conversation_id,
                    trigger_id=item.id,
                )
                try:
                    task_id = (await self.tasks.create(ctx, draft, now, work=unit)).id
                except TaskNotFound:
                    outcome = "failed"
        receipt = Fire(item.id, token, now, task_id, outcome, item.version)
        await self.store.record(ctx, receipt, context if task_id else None, unit)
        updated = _result(item, outcome, now)
        if outcome != "skipped":
            updated = replace(updated, last_fired_at=now, fire_count=item.fire_count + 1)
        await self.store.save(
            ctx,
            updated,
            unit,
            event="trigger.fired",
            fire=receipt,
            notify=item.enabled and not updated.enabled,
        )
        return receipt

    async def _absent(
        self, ctx: TenantContext, spec: TriggerSpec, slot: datetime, unit: UnitOfWork, bot: UUID
    ) -> bool:
        assert spec.window_seconds and spec.event_type
        start = slot - timedelta(seconds=spec.window_seconds)
        after = 0
        while True:
            batch = await self.store.window(ctx, spec.event_type, start, slot, after, unit)
            if any(matches(spec.condition, e, bot) for e in batch):
                return False
            if len(batch) < 200:
                return True
            after = batch[-1].id

    async def tick(self, ctx: TenantContext, key: UUID) -> Fire | None:
        async with self.store.unit(ctx) as unit:
            item = await self.store.get(ctx, key, work=unit)
            now = self.clock.now()
            if not item or not item.enabled or item.next_fire_at is None or item.next_fire_at > now:
                return None
            spec = TriggerSpec.model_validate(item.spec)
            assert spec.cron
            rule = calendar(spec.cron, spec.timezone)
            slot = item.next_fire_at if spec.catch_up == "all" else rule.at(now, previous=True)
            next_slot = rule.at(slot)
            token = "slot:" + slot.astimezone(UTC).isoformat()
            item = replace(item, next_fire_at=next_slot)
            outcome: Outcome = "queued"
            if spec.catch_up == "none" and now - slot > timedelta(seconds=5):
                outcome = "skipped"
            elif item.kind == "absence":
                if not await self.store.window_ready(ctx, key, slot, now, unit):
                    return None
                try:
                    if not await self._absent(ctx, spec, slot, unit, item.bot_id):
                        outcome = "skipped"
                except ValueError:
                    # A broken predicate is never proof that an event was absent.
                    outcome = "failed"
            return await self._issue(
                ctx,
                item,
                unit,
                token,
                {"source": item.kind, "scheduled_at": slot.isoformat()},
                outcome=outcome,
            )

    async def _settle(self, ctx: TenantContext, receipt: Fire, outcome: Outcome) -> None:
        async with self.store.unit(ctx) as unit:
            item = await self.store.get(ctx, receipt.trigger_id, work=unit)
            settled = replace(receipt, outcome=outcome)
            if not await self.store.complete(ctx, settled, unit) or not item:
                return
            # A completion from an older configuration must not disable a new one.
            if receipt.generation != item.version:
                return
            updated = _result(item, outcome, self.clock.now())
            await self.store.save(
                ctx,
                updated,
                unit,
                event="trigger.settled",
                fire=settled,
                notify=item.enabled and not updated.enabled,
            )

    async def on_event(
        self, ctx: TenantContext, event: Event, *, subscriptions: list[Trigger] | None = None
    ) -> None:
        if event.owner.kind != "user" or event.type.startswith(("trigger.", "notification.")):
            return
        if ctx.user_id != event.owner.id:
            return
        task = event.payload.get("task_id")
        if isinstance(task, str):
            receipt = await self.store.receipt(ctx, UUID(task))
            if receipt:
                status = event.payload.get("status")
                if event.type == "task.updated" and status in ("done", "cancelled", "failed"):
                    await self._settle(ctx, receipt, cast(Outcome, status))
                # Do not recursively fan out events belonging to automated tasks.
                return
        if subscriptions is None:
            subscriptions = await self.subscriptions(ctx, event.type)
        for current in subscriptions:
            if current.armed_at > event.ts:
                continue
            async with self.store.unit(ctx) as unit:
                item = await self.store.get(ctx, current.id, work=unit)
                if (
                    not item
                    or not item.enabled
                    or item.armed_at > event.ts
                    or item.kind != "event"
                    or item.spec.get("event_type") != event.type
                ):
                    continue
                spec = TriggerSpec.model_validate(item.spec)
                outcome: Outcome = "queued"
                try:
                    if not matches(spec.condition, event, item.bot_id):
                        continue
                except ValueError:
                    outcome = "failed"
                await self._issue(
                    ctx, item, unit, f"event:{event.id}", event_context(event), outcome=outcome
                )

    async def subscriptions(self, ctx: TenantContext, kind: str) -> list[Trigger]:
        found: list[Trigger] = []
        while True:
            page = await self.store.list_triggers(
                ctx, event_type=kind, after=found[-1].id if found else None, limit=200
            )
            found.extend(page)
            if len(page) < 200:
                return found
