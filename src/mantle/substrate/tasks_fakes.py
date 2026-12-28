"""In-memory tasks, runs and steering messages."""

import re
from collections import Counter
from collections.abc import AsyncIterator, Callable, Collection
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import RefId

from .conversations_fakes import InMemoryConversationStore
from .events_fakes import InMemoryEventLog, _MemoryUnitOfWork
from .protocol import Owner, UnitOfWork
from .tasks_protocol import (
    ACTIVE_RUN,
    PENDING_ACTION,
    RUN_LEASE_SECONDS,
    TEAM,
    TEAM_STOPPED,
    TRANSITIONS,
    ChatWork,
    Run,
    RunNotFound,
    Steering,
    SteeringKind,
    Task,
    TaskChanges,
    TaskConflict,
    TaskDraft,
    TaskFilter,
    TaskNotFound,
    Transition,
    keep_wake,
    next_attempt_checkpoint,
    owns_run_lease,
    resume_marker,
    run_event,
    run_status_after,
    task_event,
    wake_checkpoint,
    wake_since,
)
from .wake_protocol import PreviousRun, WakeFacts, WakePacket

type BotLookup = Callable[[TenantContext, UUID], tuple[int, str] | None]
"""The bot's ``(max_concurrent_runs, status)`` for its owner, or ``None``."""


class InMemoryTaskStore:
    def __init__(self, events: InMemoryEventLog, bots: BotLookup) -> None:
        self._events = events
        self._bots = bots
        self._tasks: dict[UUID, tuple[UUID, Task]] = {}
        self._device_jobs: dict[UUID, JsonObject] = {}
        self._runs: dict[UUID, tuple[UUID, Run]] = {}
        # When each run last went on after waiting, and how long it had worked before.
        self._timing: dict[UUID, tuple[datetime | None, timedelta]] = {}
        self.wake_metadata: dict[UUID, WakeFacts] = {}
        self.conversations: InMemoryConversationStore | None = None
        self._steering: dict[UUID, tuple[UUID, Steering, bool]] = {}

    @asynccontextmanager
    async def _work(
        self, ctx: TenantContext, work: UnitOfWork | None
    ) -> AsyncIterator[_MemoryUnitOfWork]:
        if work is not None:
            yield self._events._check_unit(ctx, work)
        else:
            async with self._events._unit_of_work(ctx) as unit:
                yield unit

    def _mine(self, ctx: TenantContext, task_id: UUID) -> Task | None:
        found = self._tasks.get(task_id)
        return None if found is None or found[0] != ctx.user_id else found[1]

    def _own_runs(self, ctx: TenantContext) -> list[Run]:
        return [run for owner, run in self._runs.values() if owner == ctx.user_id]

    async def create(
        self, ctx: TenantContext, draft: TaskDraft, now: datetime, *, work: UnitOfWork | None = None
    ) -> Task:
        if self._bots(ctx, draft.bot_id) is None:
            raise TaskNotFound
        if draft.parent_id is not None and self._mine(ctx, draft.parent_id) is None:
            raise TaskNotFound
        if draft.scope_id is not None and not draft.scope_id.startswith(f"user:{ctx.user_id}"):
            raise TaskNotFound
        task = Task(
            id=draft.id,
            bot_id=draft.bot_id,
            scope_id=draft.scope_id,
            conversation_id=draft.conversation_id,
            title=draft.title,
            description=draft.description,
            status="queued",
            waiting_on=None,
            waiting_reason=None,
            progress={},
            priority=draft.priority,
            parent_id=draft.parent_id,
            created_by=dict(draft.created_by),
            version=1,
            created_at=now,
            updated_at=now,
            has_device_job=draft.device_job is not None,
            trigger_id=draft.trigger_id,
            workflow_run_id=draft.workflow_run_id,
        )
        async with self._work(ctx, work) as unit:
            await self._events.append(ctx, task_event(ctx, task, "task.created"), uow=unit)
            self._tasks[task.id] = (ctx.user_id, task)
            if draft.device_job is not None:
                self._device_jobs[task.id] = deepcopy(draft.device_job)
            unit.undo.append(lambda: self._drop(task.id))
        return task

    def _drop(self, task_id: UUID) -> None:
        self._tasks.pop(task_id, None)
        self._device_jobs.pop(task_id, None)

    async def device_job(self, ctx: TenantContext, task_id: UUID) -> JsonObject | None:
        return deepcopy(self._device_jobs.get(task_id)) if self._mine(ctx, task_id) else None

    async def get(
        self,
        ctx: TenantContext,
        task_id: UUID,
        *,
        work: UnitOfWork | None = None,
        lock: bool = False,
    ) -> Task | None:
        return self._mine(ctx, task_id)

    async def list_tasks(
        self, ctx: TenantContext, filters: TaskFilter, *, limit: int = 50
    ) -> list[Task]:
        found = [
            task
            for owner, task in self._tasks.values()
            if owner == ctx.user_id
            and (filters.cursor is None or (task.created_at, task.id) < filters.cursor)
            and (filters.bot_id is None or task.bot_id == filters.bot_id)
            and (filters.status is None or task.status == filters.status)
            and (filters.waiting_on is None or task.waiting_on == filters.waiting_on)
            and (filters.scope_id is None or task.scope_id == filters.scope_id)
            and (filters.conversation_id is None or task.conversation_id == filters.conversation_id)
            and (
                not filters.active_only or task.status in ("queued", "running", "waiting", "paused")
            )
        ]
        found.sort(key=lambda t: (t.created_at, t.id), reverse=True)
        return found[: max(1, min(limit, 200))]

    async def update(
        self,
        ctx: TenantContext,
        task_id: UUID,
        changes: TaskChanges,
        expected_version: int,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Task:
        async with self._work(ctx, work) as unit:
            current = self._mine(ctx, task_id)
            if current is None:
                raise TaskNotFound
            if current.version != expected_version:
                raise TaskConflict(current.version)
            task = replace(
                current,
                title=current.title if changes.title is None else changes.title,
                description=current.description
                if changes.description is None
                else changes.description,
                priority=current.priority if changes.priority is None else changes.priority,
                progress=current.progress if changes.progress is None else dict(changes.progress),
                version=current.version + 1,
                updated_at=now,
            )
            await self._events.append(ctx, task_event(ctx, task, "task.updated"), uow=unit)
            self._tasks[task_id] = (ctx.user_id, task)
            unit.undo.append(lambda: self._tasks.__setitem__(task_id, (ctx.user_id, current)))
        return task

    async def transition(
        self,
        ctx: TenantContext,
        task_id: UUID,
        change: Transition,
        expected_version: int | None,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        lease: Run | None = None,
    ) -> Task:
        async with self._work(ctx, work) as unit:
            return await self._transition(ctx, task_id, change, expected_version, now, unit, lease)

    async def _transition(
        self,
        ctx: TenantContext,
        task_id: UUID,
        change: Transition,
        expected_version: int | None,
        now: datetime,
        unit: _MemoryUnitOfWork,
        lease: Run | None,
    ) -> Task:
        current = self._mine(ctx, task_id)
        if current is None:
            raise TaskNotFound
        active = next(
            (r for r in self._own_runs(ctx) if r.task_id == task_id and r.status in ACTIVE_RUN),
            None,
        )
        if lease is not None and not owns_run_lease(active, lease, now, expired=change.lost):
            raise RunNotFound
        if expected_version is not None and current.version != expected_version:
            raise TaskConflict(current.version)
        if change.to not in TRANSITIONS[current.status]:
            raise TaskConflict(current.version, reason="transition")
        task = replace(
            current,
            status=change.to,
            waiting_on=change.waiting_on,
            waiting_reason=change.reason,
            version=current.version + 1,
            updated_at=now,
        )
        self._tasks[task_id] = (ctx.user_id, task)
        unit.undo.append(lambda: self._tasks.__setitem__(task_id, (ctx.user_id, current)))
        await self._events.append(ctx, task_event(ctx, task, "task.updated"), uow=unit)
        run_status = run_status_after(change.to, lost=change.lost)
        if active is not None and run_status is not None:
            run = replace(
                active,
                status=run_status,
                checkpoint={
                    **{
                        key: value
                        for key, value in active.checkpoint.items()
                        if not (change.set_aside and key in PENDING_ACTION)
                    },
                    **change.note,
                    **resume_marker(current, run_status),
                },
                ended_at=None if run_status in ACTIVE_RUN else now,
                summary=change.summary or active.summary,
                error_code=change.error_code or active.error_code,
                lease_expires_at=active.lease_expires_at if run_status == "waiting" else None,
                lease_epoch=active.lease_epoch
                + int(
                    active.status == "waiting"
                    and run_status == "running"
                    and active.lease_expires_at is not None
                ),
            )
            resumed, worked = timing = self._timing.get(run.id, (None, timedelta()))
            if (active.status, run_status) == ("running", "waiting"):
                worked += max(now - (resumed or active.started_at), timedelta())
            elif (active.status, run_status) == ("waiting", "running"):
                resumed = now
            self._timing[run.id] = (resumed, worked)
            unit.undo.append(lambda: self._timing.__setitem__(active.id, timing))
            self._runs[run.id] = (ctx.user_id, run)
            unit.undo.append(lambda: self._runs.__setitem__(active.id, (ctx.user_id, active)))
            if run.status not in ACTIVE_RUN:
                await self._events.append(ctx, run_event(ctx, run, "run.ended"), uow=unit)
        return task

    async def stop_team(self, ctx: TenantContext, root_id: UUID, now: datetime) -> Task:
        async with self._work(ctx, None) as unit:
            current = self._mine(ctx, root_id)
            if current is None or TEAM not in current.created_by:
                raise TaskNotFound
            task = replace(
                current,
                created_by={**current.created_by, TEAM_STOPPED: True},
                version=current.version + 1,
                updated_at=now,
            )
            await self._events.append(ctx, task_event(ctx, task, "task.updated"), uow=unit)
            self._tasks[root_id] = (ctx.user_id, task)
            unit.undo.append(lambda: self._tasks.__setitem__(root_id, (ctx.user_id, current)))
        return task

    async def start_next(
        self, ctx: TenantContext, bot_id: UUID, run_id: UUID, now: datetime, *, user_limit: int
    ) -> Run | None:
        bot = self._bots(ctx, bot_id)
        if bot is None or bot[1] != "active":
            return None
        active = [
            r
            for r in self._own_runs(ctx)
            if r.status == "running"
            or (r.status == "waiting" and self._tasks[r.task_id][1].waiting_on != "user")
        ]
        if sum(r.bot_id == bot_id for r in active) >= bot[0] or len(active) >= user_limit:
            return None
        queued = [
            task
            for owner, task in self._tasks.values()
            if owner == ctx.user_id and task.bot_id == bot_id and task.status == "queued"
        ]
        if not queued:
            return None
        task = min(queued, key=lambda t: (-t.priority, t.created_at, t.id))
        previous = [r for r in self._own_runs(ctx) if r.task_id == task.id]
        last = max(previous, key=lambda r: r.attempt, default=None)
        run = Run(
            id=run_id,
            task_id=task.id,
            bot_id=bot_id,
            attempt=1 if last is None else last.attempt + 1,
            status="running",
            lease_epoch=0 if last is None else last.lease_epoch + 1,
            checkpoint={} if last is None else next_attempt_checkpoint(last.checkpoint),
            summary=None,
            error_code=None,
            started_at=now,
            ended_at=None,
            tainted_by=((f"task:{task.id}",) if task.trigger_id or task.workflow_run_id else ())
            if last is None
            else last.tainted_by,
        )
        self._runs[run_id] = (ctx.user_id, run)
        running = replace(
            task,
            status="running",
            waiting_on=None,
            waiting_reason=None,
            version=task.version + 1,
            updated_at=now,
        )
        self._tasks[task.id] = (ctx.user_id, running)
        await self._events.append(ctx, task_event(ctx, running, "task.updated"))
        await self._events.append(ctx, run_event(ctx, run, "run.started"))
        return run

    async def wake_facts(self, ctx: TenantContext, lease: Run, now: datetime) -> WakeFacts:
        run = await self.get_run(ctx, lease.id)
        if lease.lease_expires_at is None or run is None or not owns_run_lease(run, lease, now):
            raise RunNotFound
        task = self._mine(ctx, run.task_id)
        if task is None:
            raise RunNotFound

        def matches(other: Task | None) -> bool:
            if not other or (other.bot_id, other.scope_id) != (task.bot_id, task.scope_id):
                return False
            if task.id != other.id and (
                task.created_by.get("bot_version") is None
                or task.created_by.get("bot_version") != other.created_by.get("bot_version")
            ):
                return False
            return (
                task.id == other.id
                or (
                    task.trigger_id is not None
                    and task.trigger_id == other.trigger_id
                    and task.created_by.get("generation") is not None
                    and task.created_by.get("generation") == other.created_by.get("generation")
                )
                or (
                    task.workflow_run_id is not None
                    and task.workflow_run_id == other.workflow_run_id
                    and task.created_by.get("node_id") == other.created_by.get("node_id")
                )
            )

        ended = [
            r
            for r in self._own_runs(ctx)
            if r.ended_at
            and r.ended_at <= run.started_at
            and r.status != "cancelled"
            and matches(self._mine(ctx, r.task_id))
        ]
        previous = None
        if ended:
            prior = max(
                ended, key=lambda r: (r.task_id == task.id, r.ended_at or now, r.attempt, r.id)
            )
            assert prior.ended_at
            previous = PreviousRun(
                prior.id,
                prior.ended_at,
                prior.status,
                None
                if any(source.startswith(("web:", "email:")) for source in prior.tainted_by)
                else prior.summary,
                {key: prior.checkpoint.get(key) for key in ("next_step", "turn")},
            )
        since = wake_since(run, previous.ended_at if previous else task.created_at)

        def nearby(other: Task) -> bool:
            if task.conversation_id:
                return other.conversation_id == task.conversation_id
            return task.scope_id is not None and other.scope_id == task.scope_id

        counts: Counter[tuple[str, bool]] = Counter()
        for event in self._events._events:
            if (
                event.owner != Owner.user(ctx.user_id)
                or not since < event.ts <= now
                or not (task.scope_id or task.conversation_id)
            ):
                continue
            if event.type == "run.ended" and event.payload.get("status") == "failed":
                if not any(
                    str(other.id) == event.payload.get("task_id")
                    and owner == ctx.user_id
                    and nearby(other)
                    and other.bot_id == task.bot_id
                    for owner, other in self._tasks.values()
                ):
                    continue
                label = "run.failed"
            elif (
                event.type in ("record.created", "record.updated")
                and task.scope_id
                and event.scope_id == task.scope_id
            ):
                kind = str(event.payload.get("type") or "")
                label = (
                    event.type
                    + ":"
                    + (kind if re.fullmatch(r"[a-z][a-z0-9_.-]{0,47}", kind) else "other")
                )
            elif (
                event.type == "message.created"
                and (
                    event.payload.get("conversation_id") == str(task.conversation_id)
                    if task.conversation_id
                    else event.scope_id == task.scope_id
                )
                and event.actor.kind == "user"
                and event.payload.get("status") == "complete"
            ):
                label = "user.message"
            else:
                continue
            counts[label, event.trust == "untrusted"] += 1
        waiting = sorted(
            (
                other
                for owner, other in self._tasks.values()
                if owner == ctx.user_id
                and other.bot_id == task.bot_id
                and nearby(other)
                and other.status == "waiting"
                and other.waiting_on == "user"
            ),
            key=lambda other: (-other.updated_at.timestamp(), other.id),
        )
        facts = self.wake_metadata.get(task.id, WakeFacts())
        return replace(
            facts,
            questions=self.conversations.wake_questions(
                ctx, task.bot_id, task.conversation_id, task.scope_id
            )
            if self.conversations
            else facts.questions,
            waiting_tasks=tuple(other.id for other in waiting[:8]),
            previous=previous,
            changes=tuple((k, u, n) for (k, u), n in sorted(counts.items())),
        )

    async def save_wake(
        self, ctx: TenantContext, lease: Run, packet: WakePacket, now: datetime, *, work: UnitOfWork
    ) -> bool:
        async with self._work(ctx, work) as unit:
            run = await self.get_run(ctx, lease.id)
            if lease.lease_expires_at is None or run is None or not owns_run_lease(run, lease, now):
                raise RunNotFound
            saved = wake_checkpoint(run, packet)
            if saved is None:
                return False
            self._runs[run.id] = (ctx.user_id, replace(run, checkpoint=deepcopy(saved)))
            unit.undo.append(lambda: self._runs.__setitem__(run.id, (ctx.user_id, run)))
            return True

    async def checkpoint(
        self,
        ctx: TenantContext,
        run_id: UUID,
        checkpoint: JsonObject,
        progress: JsonObject | None,
        *,
        fence: tuple[Run, datetime] | None = None,
        tainted_by: Collection[RefId] = (),
    ) -> None:
        run = await self.get_run(ctx, run_id)
        if (
            run is None
            or run.status not in ACTIVE_RUN
            or (fence and not owns_run_lease(run, *fence))
        ):
            raise RunNotFound
        sources = tuple(sorted(set(run.tainted_by).union(tainted_by)))
        saved = replace(run, checkpoint=keep_wake(run, checkpoint), tainted_by=sources)
        self._runs[run_id] = (ctx.user_id, saved)
        task = self._mine(ctx, run.task_id)
        if task is not None and progress is not None:
            self._tasks[task.id] = (ctx.user_id, replace(task, progress=dict(progress)))
            await self._events.append(ctx, run_event(ctx, run, "run.progress"))

    async def runs(
        self, ctx: TenantContext, task_id: UUID, *, work: UnitOfWork | None = None
    ) -> list[Run]:
        if work is not None:
            self._events._check_unit(ctx, work)
        return sorted(
            (r for r in self._own_runs(ctx) if r.task_id == task_id), key=lambda r: r.attempt
        )

    async def get_run(self, ctx: TenantContext, run_id: UUID) -> Run | None:
        found = self._runs.get(run_id)
        return None if found is None or found[0] != ctx.user_id else found[1]

    async def claim_run(
        self,
        ctx: TenantContext,
        run_id: UUID,
        now: datetime,
        *,
        epoch: int | None = None,
        device_id: UUID | None = None,
    ) -> Run | None:
        run = await self.get_run(ctx, run_id)
        if (
            run is None
            or run.status != "running"
            or run.lease_expires_at is not None
            or (epoch is not None and run.lease_epoch != epoch)
        ):
            return None
        claimed = replace(
            run,
            device_id=device_id,
            lease_epoch=run.lease_epoch + int(device_id is not None),
            lease_expires_at=now + timedelta(seconds=RUN_LEASE_SECONDS),
        )
        self._runs[run_id] = (ctx.user_id, claimed)
        return claimed

    async def renew_run(self, ctx: TenantContext, run: Run, now: datetime) -> bool:
        current = await self.get_run(ctx, run.id)
        if (
            current is None
            or current.lease_expires_at is None
            or not owns_run_lease(current, run, now)
        ):
            return False
        renewed = replace(current, lease_expires_at=now + timedelta(seconds=RUN_LEASE_SECONDS))
        self._runs[run.id] = (ctx.user_id, renewed)
        return True

    async def check_lease(
        self, ctx: TenantContext, lease: Run, now: datetime, *, work: UnitOfWork
    ) -> bool:
        self._events._check_unit(ctx, work)
        return owns_run_lease(await self.get_run(ctx, lease.id), lease, now)

    async def steer(
        self,
        ctx: TenantContext,
        steering_id: UUID,
        run_id: UUID,
        kind: SteeringKind,
        message_id: UUID | None,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Steering:
        run = await self.get_run(ctx, run_id)
        if run is None or run.status not in ACTIVE_RUN:
            raise RunNotFound
        steering = Steering(steering_id, run_id, message_id, kind, now)
        async with self._work(ctx, work) as unit:
            self._steering[steering_id] = (ctx.user_id, steering, False)

            def undo() -> None:
                self._steering.pop(steering_id, None)

            unit.undo.append(undo)
        return steering

    async def take_steering(
        self, ctx: TenantContext, run_id: UUID, now: datetime, *, lease: Run | None = None
    ) -> list[Steering]:
        if lease is not None and not owns_run_lease(await self.get_run(ctx, run_id), lease, now):
            raise RunNotFound
        taken = [
            steering
            for owner, steering, delivered in self._steering.values()
            if owner == ctx.user_id and steering.run_id == run_id and not delivered
        ]
        for steering in taken:
            self._steering[steering.id] = (ctx.user_id, steering, True)
        return sorted(taken, key=lambda s: (s.created_at, s.id))

    def _untaken(self, ctx: TenantContext, run_id: UUID) -> list[Steering]:
        found = [
            steering
            for owner, steering, delivered in self._steering.values()
            if owner == ctx.user_id and steering.run_id == run_id and not delivered
        ]
        return sorted(found, key=lambda s: (s.created_at, s.id))

    async def owner_waits(self, ctx: TenantContext, run_id: UUID) -> bool:
        for steering in self._untaken(ctx, run_id):
            if steering.kind == "interrupt":
                return True
            if self.conversations is None:
                return True
            if steering.message_id is None:
                continue
            message = await self.conversations.get_message(ctx, steering.message_id)
            if (
                message is not None
                and message.author_kind == "user"
                and message.author_id == ctx.user_id
            ):
                return True
        return False

    async def work_in(self, ctx: TenantContext, conversation_id: UUID) -> list[ChatWork]:
        found = []
        for owner, task in self._tasks.values():
            if (
                owner != ctx.user_id
                or task.conversation_id != conversation_id
                or task.status not in ("queued", "running", "waiting")
            ):
                continue
            run = next(
                (r for r in self._own_runs(ctx) if r.task_id == task.id and r.status in ACTIVE_RUN),
                None,
            )
            unread = (
                ()
                if run is None
                else tuple(
                    s.message_id for s in self._untaken(ctx, run.id) if s.message_id is not None
                )
            )
            resumed, worked = self._timing.get(run.id if run else task.id, (None, timedelta()))
            found.append(
                ChatWork(task, run.id, unread, (resumed or run.started_at) - worked, resumed)
                if run is not None
                else ChatWork(task, None)
            )
        return sorted(found, key=lambda work: (work.task.created_at, work.task.id))
