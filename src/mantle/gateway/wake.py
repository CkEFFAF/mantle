"""Compose a wake snapshot from the same read policy and stores as the supervisor."""

from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from uuid import UUID

from mantle.attention.service import night_until
from mantle.context.protocol import KnowledgeBoundary
from mantle.context.wake import WakeBuilder
from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.models.limits import period_bounds
from mantle.runtime.permissions import ActionRequest, evaluate
from mantle.runtime.placement import Candidate
from mantle.substrate.bots_protocol import Bot
from mantle.substrate.conversations_protocol import ConversationStore
from mantle.substrate.inbox_protocol import InboxStore
from mantle.substrate.tasks_protocol import Run, Task, TaskStore
from mantle.substrate.usage_protocol import UsageStore
from mantle.substrate.wake_protocol import WakePacket


@dataclass(frozen=True, slots=True)
class PrepareWake:
    tasks: TaskStore
    usage: UsageStore
    inbox: InboxStore
    candidates: Callable[[TenantContext, tuple[UUID, ...]], Awaitable[tuple[Candidate, ...]]]
    clock: Clock
    conversations: ConversationStore | None = None

    async def __call__(
        self, ctx: TenantContext, bot: Bot, task: Task, run: Run
    ) -> WakePacket | None:
        if task.id != run.task_id or bot.id != task.bot_id or bot.id != run.bot_id:
            return None
        now = self.clock.now()
        boundary = KnowledgeBoundary(ctx.user_id, bot.scope_id, tuple(bot.projects))
        scope = task.scope_id or bot.scope_id
        if task.conversation_id:
            if self.conversations is None:
                return None
            chat = await self.conversations.get(ctx, task.conversation_id)
            if (
                not chat
                or chat.archived_at is not None
                or bot.id not in chat.bot_ids
                or not boundary.proximity(chat.scope_id)
                or evaluate(bot, ActionRequest(bot.id, run.id, "read", chat.scope_id), now).result
                != "allow"
            ):
                return None
            scope = task.scope_id or chat.scope_id
        action = ActionRequest(bot.id, run.id, "read", scope)
        if not boundary.proximity(scope) or evaluate(bot, action, now).result != "allow":
            return None
        facts = await self.tasks.wake_facts(ctx, run, now)
        if facts.previous and task.created_by.get("bot_version") != bot.version:
            facts = replace(facts, previous=replace(facts.previous, summary=None))
        hours = (await self.inbox.preferences(ctx)).quiet_hours
        until = night_until(now, hours, bot.night_policy)
        quiet = "until " + until.isoformat() if until else "inactive"
        allowed = tuple(
            dict.fromkeys(
                d
                for d in (bot.home_device, *bot.allowed_devices)
                if d is not None
                and evaluate(
                    bot, ActionRequest(bot.id, run.id, "read", scope, device_id=d), now
                ).result
                == "allow"
            )
        )
        options = await self.candidates(ctx, allowed) if allowed else ()
        online = sorted(
            {
                str(d.id)
                for d in options
                if d.id in allowed and d.owner_id == ctx.user_id and d.online
            }
        )
        constraints = (
            f"night policy: {bot.night_policy}, quiet hours: {quiet}",
            f"online allowed devices: {len(online)}/{len(allowed)}",
            *await self._budget(ctx, bot, task, now),
            *(f"device: {item}" for item in online[:4]),
        )
        return WakeBuilder().build(task, run, facts, constraints)

    async def _budget(self, ctx: TenantContext, bot: Bot, task: Task, now: datetime) -> list[str]:
        # The concrete account and model are not selected yet. Do not disclose
        # account identifiers, provider metadata, or limits on other projects.
        result: list[str] = []
        for limit in await self.usage.limits(ctx):
            project = limit.target.get("project")
            if (
                limit.target
                and limit.target.get("bot") != str(bot.id)
                and not (
                    project
                    and task.scope_id
                    and (task.scope_id == project or task.scope_id.startswith(project + "/"))
                )
            ):
                continue
            if len(result) >= 10:
                result.append("additional limits apply")
                break
            bounds = period_bounds(limit.period, now, UTC)
            if bounds:
                spent = await self.usage.spent(ctx, limit.target, limit.unit, *bounds)
                left = max(0, limit.amount - spent)
                result.append(f"{limit.period} {limit.unit} left: {left} ({limit.action})")
        windows = Counter(
            (w.kind, w.status)
            for w in await self.usage.windows(ctx)
            if w.resets_at is None or w.resets_at > now
        )
        result.extend(
            f"quota {kind} {status}: {n}" for (kind, status), n in sorted(windows.items())
        )
        return result[:12]
