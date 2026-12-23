"""In-memory twin of the private inbox."""

from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .events_protocol import EventLog
from .inbox_protocol import (
    DELIVER,
    Change,
    Cursor,
    MissingNotice,
    Notice,
    NoticeSource,
    NoticeTask,
    Preferences,
    StaleSettings,
    View,
    WorkspaceNotifications,
    changed,
    merge,
)
from .jobs_protocol import Job
from .protocol import InvalidUnitOfWork, UnitOfWork
from .workspaces_protocol import WorkspaceStore


class InMemoryInboxStore:
    def __init__(self, events: EventLog, *, workspaces: WorkspaceStore | None = None) -> None:
        self.workspaces = workspaces
        self.routes: dict[tuple[UUID, NoticeSource], WorkspaceNotifications] = {}
        self.events = events
        self.prefs: dict[UUID, Preferences] = {}
        self.items: dict[tuple[UUID, UUID], Notice] = {}
        self.task_text: dict[tuple[UUID, UUID], NoticeTask] = {}
        self.completed: set[int] = set()
        self.resolved: set[tuple[UUID, UUID]] = set()

    async def workspace_settings(
        self, ctx: TenantContext, source: NoticeSource
    ) -> WorkspaceNotifications:
        if (ctx.user_id, source) in self.routes:
            return self.routes[ctx.user_id, source]
        if self.workspaces and source.bot_id:
            return WorkspaceNotifications.parse(
                await self.workspaces.settings_for_bot(ctx, source.bot_id)
            )
        return WorkspaceNotifications()

    async def preferences(self, ctx: TenantContext) -> Preferences:
        return self.prefs.get(ctx.user_id, Preferences(version=0))

    async def save(
        self, ctx: TenantContext, data: Preferences, *, work: UnitOfWork | None = None
    ) -> Preferences:
        if (await self.preferences(ctx)).version != data.version:
            raise StaleSettings
        row = data.model_copy(update={"version": data.version + 1})
        self.prefs[ctx.user_id] = row
        await self.events.append(ctx, changed(ctx, "settings"), uow=work)
        return row

    def _previous(self, user: UUID, key: str) -> Notice | None:
        return next(
            (
                v
                for (owner, _), v in self.items.items()
                if owner == user and v.read_at is None and v.dedupe_key == key
            ),
            None,
        )

    async def deliver(
        self, ctx: TenantContext, item: Notice, *, job: Job | None = None
    ) -> Notice | None:
        if job is not None:
            if job.kind != DELIVER or job.owner_id != ctx.user_id:
                raise InvalidUnitOfWork("Inbox delivery must use the job owner")
            if job.id in self.completed:
                return None
            self.completed.add(job.id)
        previous = self._previous(ctx.user_id, item.key)
        result = merge(previous, item)
        if result is previous:
            return result
        if previous and result.id != previous.id:
            self.items[ctx.user_id, previous.id] = previous.model_copy(update={"dedupe_key": None})
        self.items[ctx.user_id, result.id] = result
        await self.events.append(ctx, changed(ctx, "received"))
        return result

    async def page(
        self,
        ctx: TenantContext,
        view: View,
        now: datetime,
        *,
        before: Cursor | None = None,
        limit: int = 50,
    ) -> tuple[list[Notice], int]:
        rows = []
        count = 0
        for (owner, _), row in self.items.items():
            if owner != ctx.user_id:
                continue
            later = row.snoozed_until is not None and row.snoozed_until > now
            active = row.delivered.in_app and not later
            unread = active and row.read_at is None
            count += int(unread)
            if {
                "later": later,
                "digest": row.delivered.digest and not later,
                "inbox": active,
                "unread": unread,
            }[view] and (before is None or (row.updated_at, row.id) < before):
                rows.append(row)
        rows.sort(key=lambda n: (n.updated_at, n.id), reverse=True)
        return rows[: max(1, min(limit, 101))], count

    async def tasks(self, ctx: TenantContext, now: datetime) -> list[NoticeTask]:
        rows, _ = await self.page(ctx, "unread", now, limit=100)
        return [
            self.task_text[ctx.user_id, row.source.task_id].model_copy(update={"notice_id": row.id})
            for row in rows
            if row.source.task_id
            and row.kind in ("task.done", "task.failed", "task.waiting")
            and (ctx.user_id, row.source.task_id) in self.task_text
        ]

    async def get(self, ctx: TenantContext, key: UUID) -> Notice:
        if (ctx.user_id, key) not in self.items:
            raise MissingNotice
        return self.items[ctx.user_id, key]

    async def change(
        self,
        ctx: TenantContext,
        ids: list[UUID],
        action: Change,
        now: datetime,
        until: datetime | None = None,
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        if not ids:
            raise MissingNotice
        rows = [await self.get(ctx, key) for key in ids]
        for row in rows:
            updates: dict[str, object] = {}
            if action == "read":
                updates = {"read_at": row.read_at or now, "dedupe_key": None, "snoozed_until": None}
            elif action == "unread":
                updates = {"read_at": None}
            else:
                updates = {
                    "snoozed_until": until if action == "snooze" else None,
                    "updated_at": now,
                }
                if action == "snooze":
                    updates["read_at"] = None
            self.items[ctx.user_id, row.id] = row.model_copy(update=updates)
        await self.events.append(ctx, changed(ctx, "updated"), uow=work)

    async def resolve(
        self,
        ctx: TenantContext,
        dedupe_key: str,
        now: datetime,
        *,
        through_event: int | None = None,
        job: Job | None = None,
    ) -> None:
        if job is not None:
            if job.kind != DELIVER or job.owner_id != ctx.user_id:
                raise InvalidUnitOfWork("Inbox delivery must use the job owner")
            if job.id in self.completed:
                return
            self.completed.add(job.id)
        ids = [
            row.id
            for (owner, _), row in self.items.items()
            if owner == ctx.user_id
            and (owner, row.id) not in self.resolved
            and row.key == dedupe_key
            and (
                through_event is None
                or (row.source.event_id is not None and row.source.event_id <= through_event)
            )
        ]
        if ids:
            await self.change(ctx, ids, "read", now)
            self.resolved.update((ctx.user_id, key) for key in ids)
