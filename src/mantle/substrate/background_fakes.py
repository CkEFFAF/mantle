"""In-memory commands left running on devices."""

from collections.abc import Callable, Collection
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .background_protocol import (
    BACKGROUND_SOURCE,
    MAX_ASKS,
    MAX_TAIL,
    RECENT,
    BackgroundCommand,
    BackgroundMissing,
    Course,
    Ending,
    Read,
    StoppedBy,
    Tracking,
)
from .protocol import UnitOfWork
from .tasks_fakes import InMemoryTaskStore


class InMemoryBackgroundStore:
    def __init__(
        self, owns: Callable[[TenantContext, UUID], bool], tasks: InMemoryTaskStore | None = None
    ) -> None:
        self._tasks = tasks
        self._owns = owns
        """Whether the device or task is this owner's."""
        self.rows: dict[tuple[UUID, UUID], BackgroundCommand] = {}

    def _mine(self, ctx: TenantContext) -> list[BackgroundCommand]:
        mine = [row for (owner, _), row in self.rows.items() if owner == ctx.user_id]
        return sorted(mine, key=lambda row: (row.started_at, row.id))

    def _recent(self, rows: list[BackgroundCommand]) -> list[BackgroundCommand]:
        ordered = sorted(rows, key=lambda r: (-(r.ended_at or r.started_at).timestamp(), r.id))
        running = [row for row in ordered if row.status == "running"]
        return running + [row for row in ordered if row.status != "running"][:RECENT]

    async def start(self, ctx: TenantContext, command: BackgroundCommand) -> None:
        if not self._owns(ctx, command.device_id) or not self._owns(ctx, command.task_id):
            raise BackgroundMissing
        self.rows[ctx.user_id, command.id] = command

    async def abandon(self, ctx: TenantContext, command_id: UUID) -> None:
        found = self.rows.get((ctx.user_id, command_id))
        if found is not None and found.status == "running":
            del self.rows[ctx.user_id, command_id]

    async def get(self, ctx: TenantContext, command_id: UUID) -> BackgroundCommand | None:
        return self.rows.get((ctx.user_id, command_id))

    async def of_bot(self, ctx: TenantContext, bot_id: UUID) -> list[BackgroundCommand]:
        return self._recent([row for row in self._mine(ctx) if row.bot_id == bot_id])

    async def of_chat(self, ctx: TenantContext, conversation_id: UUID) -> list[BackgroundCommand]:
        return [
            row
            for row in self._mine(ctx)
            if row.conversation_id == conversation_id and row.told_at is None
        ]

    async def of_project(self, ctx: TenantContext, scope_id: str) -> list[BackgroundCommand]:
        return self._recent([row for row in self._mine(ctx) if row.scope_id == scope_id])

    async def ask(self, ctx: TenantContext, command_id: UUID, text: str, now: datetime) -> bool:
        found = self.rows.get((ctx.user_id, command_id))
        if found is None or found.status != "running":
            return False
        asks = (*found.asks, text[:500])[-MAX_ASKS:]
        self.rows[ctx.user_id, command_id] = replace(found, asks=asks, ask_at=now)
        return True

    async def open(self, ctx: TenantContext) -> list[BackgroundCommand]:
        ready = []
        for row in self._mine(ctx):
            if row.told_at is not None:
                continue
            if self._tasks is not None and row.status != "running":
                task = await self._tasks.get(ctx, row.task_id)
                if task and task.status == "waiting" and task.waiting_on == "user":
                    continue
            ready.append(row)
        return ready

    async def stopping(
        self,
        ctx: TenantContext,
        command_id: UUID,
        by: StoppedBy,
        *,
        analyse: bool = False,
        rule_id: UUID | None = None,
    ) -> None:
        found = self.rows.get((ctx.user_id, command_id))
        if found is None or found.status != "running":
            return
        first = found.stopped_by is None
        self.rows[ctx.user_id, command_id] = replace(
            found,
            stopped_by=found.stopped_by or by,
            analysing=found.analysing or analyse,
            stop_rule_id=rule_id if first else found.stop_rule_id,
        )

    async def course(
        self, ctx: TenantContext, command_id: UUID, course: Course, now: datetime, *, ask: bool
    ) -> bool:
        found, c = self.rows.get((ctx.user_id, command_id)), course
        if found is None or found.status != "running":
            return False
        saved = replace(
            found,
            trend=c.way,
            trend_metric=c.metric[:128],
            best_step=c.best_step,
            best_value=c.best_value,
            after_best=c.after_best,
        )
        if saved == found:
            return False
        if ask and c.way != "up" and found.trend != c.way:
            saved = replace(saved, ask_at=now)
        self.rows[ctx.user_id, command_id] = saved
        return True

    async def finish(
        self, ctx: TenantContext, command_id: UUID, ending: Ending, now: datetime
    ) -> BackgroundCommand | None:
        found = self.rows.get((ctx.user_id, command_id))
        if found is None or found.status != "running":
            return None
        over = replace(
            found,
            status=ending.status,
            exit_code=ending.exit_code,
            log_tail=None if ending.log_tail is None else ending.log_tail[-MAX_TAIL:],
            ended_at=now,
        )
        self.rows[ctx.user_id, command_id] = over
        return over

    async def track(
        self, ctx: TenantContext, command_id: UUID, tracking: Tracking
    ) -> BackgroundCommand | None:
        found = self.rows.get((ctx.user_id, command_id))
        if found is None:
            return None
        saved = replace(
            found,
            variant_id=tracking.variant_id or found.variant_id,
            run_id=tracking.run_id or found.run_id,
            log_path=tracking.log_path or found.log_path,
            epochs=tracking.epochs or found.epochs,
        )
        self.rows[ctx.user_id, command_id] = saved
        return saved

    async def reached(
        self, ctx: TenantContext, command_id: UUID, epoch: int, epochs: int | None, now: datetime
    ) -> bool:
        found = self.rows.get((ctx.user_id, command_id))
        if (
            found is None
            or found.status != "running"
            or (found.epoch is not None and found.epoch >= epoch)
        ):
            return False
        first = found.first_epoch is None
        self.rows[ctx.user_id, command_id] = replace(
            found,
            epoch=epoch,
            epochs=epochs or found.epochs,
            epoch_at=now,
            first_epoch=epoch if first else found.first_epoch,
            first_epoch_at=now if first else found.first_epoch_at,
        )
        return True

    async def recording(self, ctx: TenantContext) -> list[BackgroundCommand]:
        return [row for row in self._mine(ctx) if row.records_open]

    async def record(
        self, ctx: TenantContext, command_id: UUID, read: Read, now: datetime
    ) -> BackgroundCommand | None:
        found = self.rows.get((ctx.user_id, command_id))
        if found is None or not found.records_open or found.records_at != read.start:
            return None
        saved = replace(
            found,
            records_at=read.end,
            points=found.points + read.points,
            goal=read.goal or found.goal,
            alerts=found.alerts + read.alerts,
            asks=(*found.asks, *read.asks)[-MAX_ASKS:],
            ask_at=now if read.asks else found.ask_at,
        )
        self.rows[ctx.user_id, command_id] = saved
        return saved

    async def recorded(self, ctx: TenantContext, command_id: UUID) -> bool:
        found = self.rows.get((ctx.user_id, command_id))
        if found is None or not found.records_open:
            return False
        self.rows[ctx.user_id, command_id] = replace(found, records_open=False)
        return True

    async def asked(
        self, ctx: TenantContext, command_id: UUID, now: datetime, *, work: UnitOfWork | None = None
    ) -> bool:
        found = self.rows.get((ctx.user_id, command_id))
        if found is None or not found.asking:
            return False
        self.rows[ctx.user_id, command_id] = replace(found, asked_at=now)
        return True

    async def uses(
        self, ctx: TenantContext, command_id: UUID, gpus: tuple[int, ...], name: str | None
    ) -> bool:
        found = self.rows.get((ctx.user_id, command_id))
        if (
            found is None
            or found.status != "running"
            or (found.gpus, found.gpu_name) == (gpus, name)
        ):
            return False
        self.rows[ctx.user_id, command_id] = replace(found, gpus=gpus, gpu_name=name)
        return True

    async def tell(
        self,
        ctx: TenantContext,
        ids: Collection[UUID],
        now: datetime,
        *,
        wake: UUID | None = None,
        work: UnitOfWork | None = None,
    ) -> list[UUID]:
        claimed = []
        for key in ids:
            found = self.rows.get((ctx.user_id, key))
            if found is not None and found.ended_at is not None and found.told_at is None:
                self.rows[ctx.user_id, key] = replace(found, told_at=now, wake_task_id=wake)
                claimed.append(key)
        return claimed

    async def checked(
        self, ctx: TenantContext, command_id: UUID, now: datetime, *, work: UnitOfWork | None = None
    ) -> bool:
        found = self.rows.get((ctx.user_id, command_id))
        if found is None or found.status != "running" or found.checked_at is not None:
            return False
        self.rows[ctx.user_id, command_id] = replace(found, checked_at=now)
        return True

    async def wakes(
        self, ctx: TenantContext, bot_id: UUID, since: datetime, *, work: UnitOfWork | None = None
    ) -> int:
        keys = {
            row.wake_task_id
            for row in self._mine(ctx)
            if row.bot_id == bot_id
            and row.wake_task_id
            and row.told_at is not None
            and row.told_at > since
        }
        if self._tasks is not None:
            keys.update(
                task.id
                for owner, task in self._tasks._tasks.values()
                if owner == ctx.user_id
                and task.bot_id == bot_id
                and task.created_at > since
                and (
                    task.created_by.get("source") == BACKGROUND_SOURCE
                    or task.created_by.get("background_wake") is True
                )
            )
        return len(keys)
