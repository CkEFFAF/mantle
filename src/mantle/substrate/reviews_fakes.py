"""Single-loop review store. Tests end a seat's task through ``finish``."""

from collections.abc import Sequence
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .duties_protocol import DutyStatus, DutyTask
from .protocol import UnitOfWork
from .reviews_protocol import (
    ENDED,
    MAX_LENSES,
    OPEN,
    Council,
    CouncilStatus,
    Lens,
    ReviewConflict,
    ReviewNotFound,
    Seat,
    Session,
    SubjectKind,
    check_seats,
    moved,
    pending,
)


class InMemoryReviewStore:
    def __init__(self, bots: dict[UUID, set[UUID]]) -> None:
        self._bots = bots
        self._councils: dict[UUID, tuple[UUID, Council]] = {}
        self._seats: dict[UUID, tuple[Seat, ...]] = {}
        self._lenses: dict[UUID, dict[str, Lens]] = {}
        self.tasks: dict[UUID, tuple[DutyTask, datetime]] = {}
        self.plans: list[tuple[UUID, int]] = []
        self.notices: list[UUID] = []

    def finish(
        self, task_id: UUID, status: DutyStatus, now: datetime, output: JsonObject | None = None
    ) -> None:
        task, _ = self.tasks[task_id]
        self.tasks[task_id] = (replace(task, status=status, output=output), now)

    def _council(self, ctx: TenantContext, council_id: UUID) -> Council:
        owner, council = self._councils.get(council_id, (None, None))
        if council is None or owner != ctx.user_id:
            raise ReviewNotFound
        return council

    def _live(self, seat: Seat) -> Seat:
        if seat.task_id is None:
            return seat
        task, changed = self.tasks[seat.task_id]
        return replace(
            seat,
            status=task.status,
            started_at=task.created_at,
            ended_at=changed if task.status in ENDED else None,
            output=deepcopy(task.output),
            executor=task.executor,
        )

    def _session(self, council: Council) -> Session:
        seats = self._seats.get(council.id, ())
        return Session(deepcopy(council), tuple(self._live(seat) for seat in seats))

    def _save(self, ctx: TenantContext, council: Council) -> None:
        if council.status in OPEN and any(
            owner == ctx.user_id
            and other.id != council.id
            and other.status in OPEN
            and (other.kind, other.subject_id) == (council.kind, council.subject_id)
            for owner, other in self._councils.values()
        ):
            raise ReviewConflict
        self._councils[council.id] = (ctx.user_id, council)

    def _move(
        self,
        ctx: TenantContext,
        council_id: UUID,
        version: int,
        allowed: frozenset[CouncilStatus],
        status: CouncilStatus,
        now: datetime,
    ) -> Council:
        return moved(self._council(ctx, council_id), version, allowed, status, now)

    def _check(self, ctx: TenantContext, seats: Sequence[Seat]) -> None:
        if any(seat.bot_id not in self._bots.get(ctx.user_id, set()) for seat in seats):
            raise ReviewNotFound

    def _cancel(self, council_id: UUID, now: datetime) -> None:
        for seat in self._seats.get(council_id, ()):
            if seat.task_id is not None and self.tasks[seat.task_id][0].status not in ENDED:
                self.finish(seat.task_id, "cancelled", now)

    async def open(self, ctx: TenantContext, council: Council, seats: Sequence[Seat] = ()) -> None:
        if council.id in self._councils:
            raise ReviewConflict
        if council.status == "planning":
            self._save(ctx, council)
            self.plans.append((council.id, council.version))
        else:
            self._check(ctx, seats)
            self._save(ctx, council)
            self._seats[council.id] = tuple(seats)

    async def get(self, ctx: TenantContext, council_id: UUID) -> Session:
        return self._session(self._council(ctx, council_id))

    async def latest(
        self, ctx: TenantContext, kind: SubjectKind, subject_id: UUID
    ) -> Session | None:
        rows = [
            council
            for owner, council in self._councils.values()
            if owner == ctx.user_id and (council.kind, council.subject_id) == (kind, subject_id)
        ]
        return self._session(max(rows, key=lambda c: (c.created_at, c.id))) if rows else None

    async def answered(
        self, ctx: TenantContext, kind: SubjectKind, subject_id: UUID
    ) -> Session | None:
        rows = [
            council
            for owner, council in self._councils.values()
            if owner == ctx.user_id and (council.kind, council.redone_id) == (kind, subject_id)
        ]
        return self._session(max(rows, key=lambda c: (c.created_at, c.id))) if rows else None

    def arrive(self, ctx: TenantContext, task_id: UUID, subject_id: UUID | None) -> None:
        """What ``review_returns.arrived`` does for one task."""
        for owner, council in list(self._councils.values()):
            if owner == ctx.user_id and council.redo_id == task_id and council.redone_id is None:
                self._save(
                    ctx, replace(council, redone_id=subject_id, redo_failed=subject_id is None)
                )

    async def planned(
        self,
        ctx: TenantContext,
        council_id: UUID,
        version: int,
        seats: Sequence[Seat],
        now: datetime,
    ) -> None:
        council = self._move(ctx, council_id, version, frozenset(("planning",)), "ready", now)
        self._check(ctx, seats)
        self._save(ctx, replace(council, plan_failed=not seats))
        self._seats[council_id] = tuple(seats)

    async def replan(
        self, ctx: TenantContext, council_id: UUID, version: int, note: str, now: datetime
    ) -> Session:
        council = self._move(ctx, council_id, version, frozenset(("ready",)), "planning", now)
        council = replace(council, note=note, plan_failed=False)
        self._save(ctx, council)
        self.plans.append((council.id, council.version))
        return self._session(council)

    async def start(
        self,
        ctx: TenantContext,
        council_id: UUID,
        version: int,
        note: str,
        seats: Sequence[Seat],
        tasks: Sequence[DutyTask],
        now: datetime,
    ) -> Session:
        check_seats(seats, tasks)
        council = self._move(
            ctx, council_id, version, frozenset(("planning", "ready")), "reviewing", now
        )
        self._check(ctx, seats)
        council = replace(council, note=note)
        self._save(ctx, council)
        self._seats[council_id] = tuple(seats)
        self.tasks.update({task.id: (deepcopy(task), now) for task in tasks})
        return self._session(council)

    async def retry(
        self, ctx: TenantContext, council_id: UUID, seat_id: UUID, task: DutyTask, now: datetime
    ) -> Session:
        council = self._council(ctx, council_id)
        council = moved(
            council, council.version, frozenset(("reviewing", "done")), "reviewing", now
        )
        seats = self._seats[council_id]
        seat = next((seat for seat in seats if seat.id == seat_id), None)
        if seat is None or seat.bot_id != task.bot_id:
            raise ReviewNotFound
        if self._live(seat).status != "failed":
            raise ReviewConflict
        self._save(ctx, council)
        self.tasks[task.id] = (deepcopy(task), now)
        self._seats[council_id] = tuple(
            replace(s, task_id=task.id) if s.id == seat_id else s for s in seats
        )
        return self._session(council)

    async def settle(
        self, ctx: TenantContext, task_id: UUID, now: datetime, *, give_up: bool = False
    ) -> bool:
        council_id = next(
            (
                council_id
                for council_id, seats in self._seats.items()
                if self._councils[council_id][0] == ctx.user_id
                and any(seat.task_id == task_id for seat in seats)
            ),
            None,
        )
        if council_id is None:
            return False
        council = self._council(ctx, council_id)
        if give_up and self.tasks[task_id][0].status == "running":
            self.finish(task_id, "failed", now)
        if council.status != "reviewing" or pending(self._session(council).seats):
            return False
        self._save(ctx, moved(council, council.version, frozenset(("reviewing",)), "done", now))
        self.notices.append(council_id)
        return True

    async def stop(
        self, ctx: TenantContext, council_id: UUID, version: int, now: datetime
    ) -> Session:
        council = self._move(ctx, council_id, version, OPEN, "stopped", now)
        self._save(ctx, council)
        self._cancel(council_id, now)
        return self._session(council)

    async def adopt(
        self,
        ctx: TenantContext,
        council_id: UUID,
        version: int,
        adopted: JsonObject,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Session:
        council = self._move(
            ctx, council_id, version, frozenset(("reviewing", "done", "stopped")), "adopted", now
        )
        council = replace(council, adopted=deepcopy(adopted))
        self._save(ctx, council)
        self._cancel(council_id, now)
        return self._session(council)

    async def handed(
        self,
        ctx: TenantContext,
        council_id: UUID,
        task_id: UUID,
        *,
        after: UUID | None = None,
        work: UnitOfWork | None = None,
    ) -> None:
        council = self._council(ctx, council_id)
        if (
            council.status != "adopted"
            or council.redone_id is not None
            or council.redo_id != after
            or council.redo_failed != (after is not None)
        ):
            raise ReviewConflict
        self._save(ctx, replace(council, redo_id=task_id, redo_failed=False))

    async def history(self, ctx: TenantContext, kind: SubjectKind) -> list[JsonObject]:
        rows = [
            council
            for owner, council in self._councils.values()
            if owner == ctx.user_id and council.kind == kind and council.adopted is not None
        ]
        rows.sort(key=lambda c: (c.created_at, c.id), reverse=True)
        return [deepcopy(c.adopted) for c in rows[:20] if c.adopted is not None]

    async def lenses(self, ctx: TenantContext) -> list[Lens]:
        rows = self._lenses.get(ctx.user_id, {}).values()
        return sorted(rows, key=lambda x: (x.created_at, x.id), reverse=True)

    async def keep(self, ctx: TenantContext, lens: Lens) -> None:
        kept = self._lenses.setdefault(ctx.user_id, {})
        old = kept.get(lens.lens)
        if old is None and len(kept) >= MAX_LENSES:
            raise ReviewConflict
        kept[lens.lens] = lens if old is None else replace(old, looks_at=lens.looks_at)

    async def forget(self, ctx: TenantContext, lens_id: UUID) -> None:
        kept = self._lenses.get(ctx.user_id, {})
        name = next((lens.lens for lens in kept.values() if lens.id == lens_id), None)
        if name is None:
            raise ReviewNotFound
        del kept[name]
