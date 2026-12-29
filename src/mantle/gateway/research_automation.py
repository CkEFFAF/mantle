"""Where the high level of research automation runs (0026): the loop that starts its tasks, and
the writes that count without the owner."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfoNotFoundError

from fastapi import FastAPI, Request

from mantle.auth.principal import background_principal
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.research.automation import Automations, Look, Unplanned, course_text
from mantle.research.queue import Queues
from mantle.research.rules import Rules
from mantle.research.runs import Runs
from mantle.research.weekly import Weeklies
from mantle.substrate.background import PostgresBackgroundStore
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.database import CONNECTION_ERRORS, Database
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_audit import research_actor
from mantle.substrate.research_automation import PostgresAutomationStore
from mantle.substrate.research_automation_protocol import LOOK_AT, looks_of
from mantle.substrate.research_candidates import PostgresCandidateStore
from mantle.substrate.research_candidates_protocol import Candidate, CandidateConflict
from mantle.substrate.research_findings import PostgresFindingStore
from mantle.substrate.research_queue import PostgresQueueStore
from mantle.substrate.research_queue_protocol import mode_of
from mantle.substrate.research_records import PostgresExpRecordStore
from mantle.substrate.research_reports import PostgresReportWork
from mantle.substrate.research_rules import PostgresRuleStore
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_weekly import PostgresWeeklyStore
from mantle.substrate.run_limits import PostgresRunLimitStore
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.workspaces import PostgresWorkspaceStore

from .readiness import DatabaseProvider
from .routes.research_boards import build_boards
from .training_watch import Courses

_LOG = logging.getLogger(__name__)
_EVERY_S = 60.0
_PLAN_AFTER = timedelta(minutes=1)
type Adopt = Callable[[TenantContext, Candidate, datetime], Awaitable[str | None]]


def build_weeklies(database: Database, clock: Clock, ids: IdSource) -> Weeklies:
    return Weeklies(
        PostgresWeeklyStore(database, PostgresEventLog(database, clock)),
        PostgresExpRecordStore(database),
        build_boards(database, ids, clock),
        clock,
        ids,
    )


def build_automations(database: Database, clock: Clock, ids: IdSource) -> Automations:
    log = PostgresEventLog(database, clock)
    return Automations(
        PostgresAutomationStore(database),
        PostgresBotStore(database, log),
        PostgresDutyStore(database, log),
        PostgresConversationStore(database, log),
        PostgresTaskStore(database, log),
        PostgresRunLimitStore(database),
        clock,
        ids,
        database.unit_of_work,
        PostgresWorkspaceStore(database).automation_allowed,
        build_weeklies(database, clock, ids),
    )


def place_of(done: int | None, total: int | None) -> str:
    if done is None:
        return ""
    return f"第 {done}/{total} 轮" if total and total >= done else f"第 {done} 轮"


def due_look(run_id: UUID, done: int | None, total: int | None, marks: tuple[int, ...]) -> str:
    """The key of the latest epoch it should be looked at and has reached, or nothing. At its
    last epoch it is over by itself."""
    if done is None or total is not None and done >= total:
        return ""
    reached = [n for n in marks if n <= done]
    return f"{run_id}:{reached[-1]}" if reached else ""


class QueueWatch:
    """Follows the trainings of the queue as TrainingWatch follows background commands: keeps
    where their main metric is going, and says which should be looked at. It stops nothing."""

    def __init__(self, database: Database, clock: Clock, ids: IdSource) -> None:
        log = PostgresEventLog(database, clock)
        self._clock = clock
        self._queue = PostgresQueueStore(database, log)
        self._places = Queues(self._queue, PostgresResearchStore(database, log), ids, clock.now)
        self._devices = PostgresDeviceRegistry(database, log)
        self._work = PostgresBackgroundStore(database)
        self._experiments = PostgresExperimentStore(database)
        self._level = PostgresAutomationStore(database)
        rules = Rules(
            PostgresRuleStore(database, log),
            PostgresResearchStore(database, log),
            PostgresFindingStore(database, log),
            self._experiments,
            ids,
            clock.now,
            PostgresBotStore(database, log),
        )
        self._courses = Courses(rules, PostgresExpRecordStore(database))

    async def looks(self, ctx: TenantContext, scope: str) -> list[Look]:
        default, found = (await self._level.get(ctx)).look_at, list[Look]()
        for row in await self._queue.trainings(ctx, scope):
            if row.done is None:
                continue  # Nothing reported yet, or no training at all.
            place = place_of(row.done, row.total)
            key = due_look(row.run_id, row.done, row.total, looks_of(row.said, row.env, default))
            if key:
                why = f"到了设定的第 {key.rsplit(':', 1)[1]} 轮"
                found.append(Look(row.run_id, row.ref, key, why, place, row.submitted_by))
            seen = await self._courses.of(ctx, scope, row.run_id, row.variant_id)
            if seen is None:
                continue
            course, policy = seen
            said: JsonObject = {
                "way": course.way,
                "metric": course.metric,
                "best_step": course.best_step,
                "best_value": course.best_value,
                "after_best": course.after_best,
            }
            if said != row.course:
                await self._queue.set_course(ctx, row.item_id, row.run_id, said)
            if policy.acts and course.way != "up":
                key = f"{row.run_id}:{course.way}:{course.best_step}"
                found.append(
                    Look(row.run_id, row.ref, key, course_text(said), place, row.submitted_by)
                )
        await self._background(ctx, scope, default)
        return found

    async def unplanned(self, ctx: TenantContext, scope: str) -> list[Unplanned]:
        """Waiting runs nobody has said how to place. Whoever submits a run has a moment for it."""
        before = self._clock.now() - _PLAN_AFTER
        return [
            Unplanned(i.id, i.submitted_by)
            for i in await self._queue.items(ctx, scope, states=("queued",))
            if mode_of(i) == "auto"
            and "gpu_mem_gb" not in i.resources
            and i.submitted_at is not None
            and i.submitted_at < before
        ]

    async def idle(self, ctx: TenantContext, scope: str) -> tuple[list[tuple[UUID, str]], int]:
        """Devices with cards nobody uses, by id and name, and how many runs wait elsewhere."""
        found = await self._places.idle(ctx, scope)
        named = []
        for row in found:
            device = await self._devices.get(ctx, row.device_id)
            if device is not None and device.revoked_at is None:
                cards = "、".join(str(c) for c in row.cards)
                named.append((row.device_id, f"{device.name} 的 GPU {cards}"))
        return named, max((len(row.waiting) for row in found), default=0)

    async def _background(self, ctx: TenantContext, scope: str, default: tuple[int, ...]) -> None:
        """A command Mantle runs has a bot that waits for it, so that one is asked."""
        for row in await self._work.open(ctx):
            if row.status != "running" or row.run_id is None or row.scope_id != scope:
                continue
            if row.epoch is None:
                continue
            run = await self._experiments.get(ctx, row.run_id)
            marks = looks_of(run.summary.get(LOOK_AT) if run else None, None, default)
            key = due_look(row.run_id, row.epoch, row.epochs, marks)
            now = self._clock.now()
            if key and await self._level.claim(ctx, scope, "look", [key], "sent", row.id, now):
                mark = key.rsplit(":", 1)[1]
                text = f"到了设定的第 {mark} 轮，看看是否还值得占着 GPU 继续跑"
                await self._work.ask(ctx, row.id, text, now)


async def sweep(database: Database, clock: Clock, ids: IdSource) -> int:
    """Every project of every owner who chose the high level."""
    service, work = build_automations(database, clock, ids), PostgresReportWork(database)
    log = PostgresEventLog(database, clock)
    experiments = PostgresExperimentStore(database)
    runs = Runs(
        PostgresRunInfoStore(database, log), PostgresResearchStore(database, log), clock.now
    )
    watch = QueueWatch(database, clock, ids)
    started, high = 0, dict[UUID, bool]()
    cursor: tuple[UUID, str] | None = None
    while rows := await work.projects(cursor, 100):
        for owner, scope, zone in rows:
            ctx = background_principal(owner).tenant()
            try:
                if owner not in high:
                    high[owner] = (await service.store.get(ctx)).high
                    if high[owner]:
                        # A run whose process vanished ends here, not when somebody looks.
                        await runs.reconcile(ctx, experiments)
                started += await service.look(ctx, scope, await watch.looks(ctx, scope))
                started += await service.plan(ctx, scope, await watch.unplanned(ctx, scope))
                started += await service.fill(ctx, scope, *await watch.idle(ctx, scope))
                if high[owner]:
                    started += await service.tick(ctx, scope, zone)
            except CONNECTION_ERRORS:
                raise
            except ZoneInfoNotFoundError:
                _LOG.warning("Research automation: unknown time zone")
            except Exception as error:  # noqa: BLE001 - go on with the other projects.
                _LOG.warning("Research automation failed (%s)", type(error).__name__)
        cursor = rows[-1][:2]
        if len(rows) < 100:
            break
    return started


async def follow_automation(app: FastAPI) -> None:
    provider: DatabaseProvider = app.state.databases
    clock: Clock = app.state.supervision_clock
    ids: IdSource = app.state.supervision_ids
    while True:
        try:
            database = await provider.get()
            if database is not None and await database.schema_ready():
                if await sweep(database, clock, ids):
                    app.state.supervision_run_wake.set()
        except CONNECTION_ERRORS:
            _LOG.warning("Research automation waiting for PostgreSQL")
        await asyncio.sleep(_EVERY_S)


def build_queues(app: FastAPI) -> Callable[[], Awaitable[Queues]]:
    async def build() -> Queues:
        from .routes.research_queue import queues

        return await queues(Request({"type": "http", "app": app, "headers": [], "state": {}}))

    return build


def build_adopt(app: FastAPI, database: Database, clock: Clock) -> Adopt:
    async def adopt(ctx: TenantContext, row: Candidate, began: datetime) -> str | None:
        """Make a suggestion count at once, with the services the owner's own yes uses. Returns
        why it could not; it then waits for the owner like any other."""
        from .routes.research_apply import NotApplied, apply_candidate, draft_target

        request = Request({"type": "http", "app": app, "headers": [], "state": {}})
        seq = None
        try:
            with research_actor(clock, "bot", row.bot_id):
                if row.tool == "research.doc.draft":
                    target = await draft_target(request, ctx, row)
                    if target is None:
                        raise NotApplied("要更新的文档找不到了")
                    if target.changed_at is not None and target.changed_at > began:
                        raise NotApplied(f"{target.code} 在你读过之后又改过，留给用户决定")
                    seq = target.seq
                await apply_candidate(
                    request, ctx, row, "update" if seq is not None else "new", seq, auto=True
                )
                await PostgresCandidateStore(database, PostgresEventLog(database, clock)).decide(
                    ctx, row.scope_id, row.id, "accepted", row.version, clock.now(), auto=True
                )
        except NotApplied as error:
            return str(error)
        except CandidateConflict:
            return "用户刚刚处理过它"
        return None

    return adopt
