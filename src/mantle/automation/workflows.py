"""Replay a pinned graph against a durable step ledger. Each transition is atomic."""

from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from math import isfinite
from uuid import UUID

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_protocol import BotStore
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.tasks_protocol import TaskDraft, TaskNotFound, TaskStore, Transition
from mantle.substrate.workflows_protocol import (
    RunStatus,
    Step,
    Workflow,
    WorkflowConflict,
    WorkflowMissing,
    WorkflowRun,
    WorkflowStore,
)

from .conditions import evaluate
from .graph import (
    ApprovalNode,
    BranchNode,
    LoopNode,
    Metric,
    NotifyNode,
    ParallelNode,
    TaskNode,
    ToolNode,
    WaitNode,
    WorkflowChanges,
    WorkflowDefinition,
    WorkflowGraph,
    WorkflowNode,
    WorkflowSignal,
    bounded,
)


@dataclass(frozen=True, slots=True)
class Visit:
    node: WorkflowNode
    attempt: int
    step: Step | None
    iteration: int


def frontier(graph: WorkflowGraph, steps: tuple[Step, ...]) -> list[Visit]:
    """Walk recorded choices without repeating effects. All parallel arms must finish."""
    ledger = {(s.node_id, s.attempt): s for s in steps}
    counts: Counter[str] = Counter()
    ready: list[Visit] = []

    def block(nodes: list[WorkflowNode], iteration: int = 0) -> bool:
        for node in nodes:
            index = 0
            while True:
                counts[node.id] += 1
                attempt = counts[node.id]
                step = ledger.get((node.id, attempt))
                if step is None or step.status == "waiting":
                    ready.append(
                        Visit(
                            node, attempt, step, index if isinstance(node, LoopNode) else iteration
                        )
                    )
                    return False
                if step.status != "done":
                    raise WorkflowConflict
                if isinstance(node, LoopNode) and step.output["repeat"]:
                    index += 1
                    if not block(node.body, index):
                        return False
                    continue
                if isinstance(node, BranchNode):
                    if not block(
                        node.if_true if step.output["matched"] else node.if_false, iteration
                    ):
                        return False
                if isinstance(node, ParallelNode):
                    # Materialize every branch, including those after the first wait.
                    finished = [block(branch, iteration) for branch in node.branches]
                    if not all(finished):
                        return False
                break
        return True

    block(graph.nodes)
    return ready


def _next(run: WorkflowRun, graph: WorkflowGraph, now: datetime) -> WorkflowRun:
    ready = frontier(graph, run.steps)
    if not ready:
        return replace(
            run,
            status="done",
            active_nodes=(),
            wake_at=None,
            ended_at=now,
            stop={"reason": "completed"},
        )
    due: list[datetime] = []
    if graph.stop.deadline:
        due.append(graph.stop.deadline)
    if graph.stop.metric or graph.stop.max_tokens:
        due.append(now + timedelta(seconds=1))
    for visit in ready:
        if not visit.step:
            due.append(now)
        else:
            if visit.step.wake_at:
                due.append(visit.step.wake_at)
            if isinstance(visit.node, (TaskNode, ApprovalNode)) or (
                isinstance(visit.node, WaitNode) and visit.node.metric
            ):
                due.append(now + timedelta(seconds=1))
    return replace(
        run,
        active_nodes=tuple(v.node.id for v in ready),
        status="running" if any(v.step is None for v in ready) else "waiting",
        wake_at=min(due, default=None),
    )


def _apply(run: WorkflowRun, steps: list[Step]) -> WorkflowRun:
    ordered = list(run.steps)
    values = run.variables.copy()
    for change in steps:
        # Private inputs go only to the step receipt. A replay needs its outcome.
        step = replace(change, input={})
        if step.ordinal > len(ordered):
            ordered.append(step)
        else:
            ordered[step.ordinal - 1] = step
        if step.status == "done":
            values[step.node_id] = step.output
    return replace(run, steps=tuple(ordered), variables=values, revision=run.revision + 1)


class WorkflowEngine:
    def __init__(
        self, store: WorkflowStore, tasks: TaskStore, bots: BotStore, clock: Clock, ids: IdSource
    ) -> None:
        self.store = store
        self.tasks = tasks
        self.bots = bots
        self.clock = clock
        self.ids = ids

    async def _resources(self, ctx: TenantContext, graph: WorkflowGraph, unit: UnitOfWork) -> None:
        # Resolve references within the owner transaction, including inactive branches.
        pending = list(graph.nodes)
        bots: set[UUID] = set()
        fields: set[tuple[UUID, str]] = set()
        if graph.stop.metric:
            fields.add((graph.stop.metric.record_id, graph.stop.metric.field))
        while pending:
            node = pending.pop()
            if isinstance(node, (TaskNode, ApprovalNode)):
                bots.add(node.bot_id)
            elif isinstance(node, ToolNode):
                fields.add((node.args.record_id, node.args.field))
            elif isinstance(node, ParallelNode):
                for part in node.branches:
                    pending.extend(part)
            elif isinstance(node, BranchNode):
                pending.extend(node.if_true)
                pending.extend(node.if_false)
            if isinstance(node, LoopNode):
                pending.extend(node.body)
            if isinstance(node, (LoopNode, WaitNode)) and node.metric:
                fields.add((node.metric.record_id, node.metric.field))
        for bot in sorted(bots):
            if not await self.bots.get(ctx, bot, work=unit):
                raise WorkflowMissing
        for key, name in sorted(fields):
            await self.store.read(ctx, key, name, unit)

    async def validate_resources(self, ctx: TenantContext, graph: WorkflowGraph) -> None:
        async with self.store.unit(ctx, None) as unit:
            await self._resources(ctx, graph, unit)

    async def create(
        self,
        ctx: TenantContext,
        body: WorkflowDefinition,
        *,
        work: UnitOfWork | None = None,
        imported: bool = False,
    ) -> Workflow:
        now = self.clock.now()
        bounded({"name": body.name})
        item = Workflow(
            self.ids(),
            body.name,
            1,
            body.graph.model_dump(mode="json", exclude_none=True),
            body.enabled,
            now,
            now,
            source="import" if imported else "user",
        )
        async with self.store.unit(ctx, work) as unit:
            await self._resources(ctx, body.graph, unit)
            await self.store.define(ctx, item, unit)
        return item

    async def fetch(
        self, ctx: TenantContext, key: UUID, work: UnitOfWork | None = None
    ) -> Workflow:
        item = await self.store.get(ctx, key, work=work)
        if not item:
            raise WorkflowMissing
        return item

    async def change(
        self, ctx: TenantContext, key: UUID, body: WorkflowChanges, *, delete: bool = False
    ) -> Workflow:
        async with self.store.unit(ctx) as unit:
            item = await self.fetch(ctx, key, unit)
            if item.version != body.version:
                raise WorkflowConflict
            if not delete and body.graph is None and body.enabled is None and body.name is None:
                raise ValueError("Empty patch")
            bounded({"name": body.name})
            now = self.clock.now()
            updated = replace(
                item,
                name=body.name or item.name,
                version=item.version + 1,
                graph=body.graph.model_dump(mode="json", exclude_none=True)
                if body.graph
                else item.graph,
                enabled=not delete and (item.enabled if body.enabled is None else body.enabled),
                updated_at=now,
                deleted_at=now if delete else None,
            )
            if body.graph:
                await self._resources(ctx, body.graph, unit)
            await self.store.define(ctx, updated, unit)
            return updated

    async def start(
        self,
        ctx: TenantContext,
        key: UUID,
        inputs: JsonObject,
        *,
        version: int | None = None,
        work: UnitOfWork | None = None,
    ) -> WorkflowRun:
        async with self.store.unit(ctx, work) as unit:
            item = await self.fetch(ctx, key, unit)
            if not item.enabled or (version is not None and version != item.version):
                raise WorkflowConflict
            if not await self.store.active(ctx, unit):
                raise WorkflowMissing
            now = self.clock.now()
            graph = WorkflowGraph.model_validate(item.graph)
            run = WorkflowRun(
                self.ids(),
                key,
                item.version,
                item.graph,
                bounded(inputs),
                now,
                (graph.nodes[0].id,),
                now,
                max_tokens=graph.stop.max_tokens,
            )
            await self.store.persist(ctx, run, [], now, unit)
            return run

    async def inspect(
        self, ctx: TenantContext, key: UUID, work: UnitOfWork | None = None
    ) -> WorkflowRun:
        run = await self.store.run(ctx, key, work=work)
        if not run:
            raise WorkflowMissing
        return run

    async def _metric(self, ctx: TenantContext, rule: Metric, unit: UnitOfWork) -> bool:
        value = await self.store.read(ctx, rule.record_id, rule.field, unit)
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not isfinite(value):
            raise ValueError("Unusable metric")
        target = rule.value
        return {
            "gte": value >= target,
            "lte": value <= target,
            "lt": value < target,
            "gt": value > target,
            "eq": value == target,
        }[rule.op]

    async def _stop(
        self,
        ctx: TenantContext,
        run: WorkflowRun,
        graph: WorkflowGraph,
        now: datetime,
        unit: UnitOfWork,
    ) -> str | None:
        if not await self.store.active(ctx, unit):
            return "inactive_owner"
        rule = graph.stop
        if rule.deadline and now >= rule.deadline:
            return "deadline"
        if rule.max_tokens and (run.budget_blocked or run.spent_tokens >= rule.max_tokens):
            return "token_budget"
        if rule.metric and await self._metric(ctx, rule.metric, unit):
            return "metric"
        return None

    async def _end(
        self,
        ctx: TenantContext,
        run: WorkflowRun,
        now: datetime,
        unit: UnitOfWork,
        status: RunStatus,
        reason: str,
        failure: Step | None = None,
    ) -> WorkflowRun:
        changes = [failure] if failure else []
        for step in run.steps:
            if step.status != "waiting":
                continue
            if step.task_id:
                task = await self.tasks.get(ctx, step.task_id, work=unit, lock=True)
                if (
                    task
                    and task.workflow_run_id == run.id
                    and task.status not in ("done", "failed", "cancelled")
                ):
                    await self.tasks.transition(
                        ctx, task.id, Transition("cancelled"), task.version, now, work=unit
                    )
            if step.approval_id:
                await self.store.decision(ctx, step.approval_id, run.id, now, unit, cancel=True)
            if not failure or failure.id != step.id:
                changes.append(replace(step, status="cancelled", ended_at=now, wake_at=None))
        ended = replace(
            _apply(run, changes),
            status=status,
            stop={"reason": reason},
            ended_at=now,
            active_nodes=(),
            wake_at=None,
        )
        await self.store.persist(ctx, ended, changes, now, unit)
        return ended

    async def cancel(self, ctx: TenantContext, key: UUID) -> WorkflowRun:
        async with self.store.unit(ctx) as unit:
            run = await self.inspect(ctx, key, unit)
            if run.ended_at:
                return run
            return await self._end(ctx, run, self.clock.now(), unit, "cancelled", "cancelled")

    async def signal(
        self,
        ctx: TenantContext,
        key: UUID,
        signal: WorkflowSignal,
        *,
        work: UnitOfWork | None = None,
    ) -> WorkflowRun:
        async with self.store.unit(ctx, work) as unit:
            run = await self.inspect(ctx, key, unit)
            if run.ended_at:
                raise WorkflowConflict
            graph = WorkflowGraph.model_validate(run.graph)
            now = self.clock.now()
            reason = await self._stop(ctx, run, graph, now, unit)
            if reason:
                return await self._end(
                    ctx,
                    run,
                    now,
                    unit,
                    "cancelled" if reason == "inactive_owner" else "done",
                    reason,
                )
            for visit in frontier(graph, run.steps):
                node, step = visit.node, visit.step
                if not (
                    step
                    and isinstance(node, WaitNode)
                    and node.id == signal.node_id
                    and node.signal == signal.name
                    and step.attempt == signal.attempt
                ):
                    continue
                if step.wake_at and now >= step.wake_at:
                    raise WorkflowConflict
                payload = bounded(signal.payload, 4096)
                if node.condition and not evaluate(
                    node.condition,
                    {"inputs": run.inputs, "steps": run.variables, "signal": payload},
                ):
                    raise WorkflowConflict
                return await self._commit(
                    ctx,
                    run,
                    graph,
                    replace(
                        step, status="done", ended_at=now, output={"signal": payload}, wake_at=None
                    ),
                    now,
                    unit,
                )
            raise WorkflowConflict

    async def _commit(
        self,
        ctx: TenantContext,
        run: WorkflowRun,
        graph: WorkflowGraph,
        step: Step,
        now: datetime,
        unit: UnitOfWork,
    ) -> WorkflowRun:
        next_run = _next(_apply(run, [step]), graph, now)
        await self.store.persist(ctx, next_run, [step], now, unit)
        return next_run

    async def advance(
        self, ctx: TenantContext, key: UUID, revision: int, *, exhausted: bool = False
    ) -> WorkflowRun | None:
        async with self.store.unit(ctx) as unit:
            run = await self.store.run(ctx, key, work=unit)
            now = self.clock.now()
            if (
                not run
                or run.revision != revision
                or not run.wake_at
                or run.wake_at > now
                or run.ended_at
            ):
                return run
            if exhausted:
                return await self._end(ctx, run, now, unit, "failed", "wake_exhausted")
            graph = WorkflowGraph.model_validate(run.graph)
            try:
                reason = await self._stop(ctx, run, graph, now, unit)
            except (WorkflowMissing, ValueError, OverflowError):
                return await self._end(ctx, run, now, unit, "failed", "invalid_metric")
            if reason:
                status: RunStatus = "cancelled" if reason == "inactive_owner" else "done"
                return await self._end(ctx, run, now, unit, status, reason)
            for visit in frontier(graph, run.steps):
                step = visit.step or Step(
                    self.ids(),
                    visit.node.id,
                    visit.attempt,
                    len(run.steps) + 1,
                    visit.node.kind,
                    "waiting",
                    now,
                )
                try:
                    updated = await self._visit(ctx, run, visit, step, now, unit)
                except (WorkflowMissing, TaskNotFound, ValueError, OverflowError):
                    updated = replace(
                        step,
                        status="failed",
                        ended_at=now,
                        wake_at=None,
                        output={"reason": "invalid_input"},
                    )
                if updated is None:
                    continue
                if updated.status == "failed":
                    return await self._end(
                        ctx, run, now, unit, "failed", str(updated.output["reason"]), updated
                    )
                return await self._commit(ctx, run, graph, updated, now, unit)
            # Waiting on tasks or a metric. Schedule the next check without publishing duplicate events.
            waiting = _next(_apply(run, []), graph, now)
            await self.store.persist(ctx, waiting, [], now, unit)
            return waiting

    async def _visit(
        self,
        ctx: TenantContext,
        run: WorkflowRun,
        visit: Visit,
        step: Step,
        now: datetime,
        unit: UnitOfWork,
    ) -> Step | None:
        node = visit.node
        data: JsonObject = {
            "inputs": run.inputs,
            "steps": run.variables,
            "iteration": visit.iteration,
        }
        output: JsonObject = {}

        def fail(reason: str) -> Step:
            return replace(
                step, status="failed", wake_at=None, ended_at=now, output={"reason": reason}
            )

        if isinstance(node, TaskNode):
            if not visit.step:
                bot = await self.bots.get(ctx, node.bot_id, work=unit)
                if not bot or bot.status != "active":
                    return fail("bot_unavailable")
                context = bounded(data, 262144)
                template = node.task_template
                stop = run.graph.get("stop")
                stop_fields: JsonObject = {}
                if isinstance(stop, dict):
                    if isinstance(deadline := stop.get("deadline"), str):
                        stop_fields["deadline"] = deadline
                    if stop.get("metric"):
                        stop_fields["metric"] = True
                draft = TaskDraft(
                    self.ids(),
                    node.bot_id,
                    template.title,
                    {
                        "kind": "workflow",
                        "source": "workflow",
                        "bot_version": bot.version,
                        "stop": stop_fields,
                        "trust": "untrusted",
                        "id": str(run.id),
                        "node_id": node.id,
                        "attempt": step.attempt,
                    },
                    description=template.description,
                    priority=template.priority,
                    scope_id=bot.scope_id,
                    workflow_run_id=run.id,
                )
                created = await self.tasks.create(ctx, draft, now, work=unit)
                return replace(step, task_id=created.id, input=context)
            if not step.task_id:
                return fail("task_missing")
            task = await self.tasks.get(ctx, step.task_id, work=unit, lock=True)
            if not task or task.workflow_run_id != run.id:
                return fail("task_missing")
            if task.status in ("failed", "cancelled"):
                return fail("task_" + task.status)
            if task.status != "done":
                return None
            output = {"task_id": str(task.id), "status": task.status}
        elif isinstance(node, ApprovalNode):
            if not visit.step:
                if not await self.bots.get(ctx, node.bot_id, work=unit):
                    return fail("bot_unavailable")
                key = self.ids()
                expires = now + timedelta(seconds=node.timeout_seconds)
                await self.store.review(
                    ctx, key, run.id, node.bot_id, node.id, node.summary, expires, now, unit
                )
                return replace(step, approval_id=key, wake_at=expires)
            if not step.approval_id:
                return fail("approval_missing")
            decision = await self.store.decision(ctx, step.approval_id, run.id, now, unit)
            if decision == "pending":
                return None
            if decision != "approved":
                return fail("approval_" + decision)
            output = {"approved": True}
        elif isinstance(node, WaitNode):
            if node.metric and await self._metric(ctx, node.metric, unit):
                output = {"matched": True}
            elif not visit.step:
                duration = node.seconds or node.timeout_seconds
                return replace(
                    step, wake_at=now + timedelta(seconds=duration) if duration else None
                )
            elif not step.wake_at or now < step.wake_at:
                return None
            elif not node.seconds:
                return fail("timeout")
        elif isinstance(node, ToolNode):
            value = await self.store.read(ctx, node.args.record_id, node.args.field, unit)
            if isinstance(value, (dict, list)):
                return fail("invalid_field")
            output = bounded({"value": value}, 2048)
        elif isinstance(node, BranchNode):
            output = {"matched": evaluate(node.condition, data)}
        elif isinstance(node, LoopNode):
            repeat = visit.iteration < node.max_iterations
            if repeat and node.until and evaluate(node.until, data):
                repeat = False
            if repeat and node.metric and await self._metric(ctx, node.metric, unit):
                repeat = False
            output = {"repeat": repeat, "iteration": visit.iteration}
        elif isinstance(node, NotifyNode):
            step = replace(step, input={"text": node.text})
            output = {"queued": True}
        return replace(step, status="done", ended_at=now, wake_at=None, output=output)
