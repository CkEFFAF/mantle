"""Run owner-submitted device steps without passing command material through a model."""

from collections.abc import Awaitable, Callable
from dataclasses import replace
from uuid import UUID

from pydantic import ValidationError

from mantle.core.permissions import ActionClass
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_protocol import Bot, BotStore
from mantle.substrate.device_access_protocol import ApprovalDraft, DeviceAccessStore, normal_path
from mantle.substrate.tasks_protocol import (
    Run,
    RunNotFound,
    Task,
    TaskStore,
    Transition,
    owns_run_lease,
)

from .permissions import ActionRequest, evaluate
from .placement import Candidate, Choice, DeviceJob, choose
from .protocol import DeviceBridge, DeviceOffline, ProgressSink
from .tasks import TaskService
from .tool_permissions import ToolPermissions
from .tools import ToolContext, ToolError

type Candidates = Callable[[TenantContext, tuple[UUID, ...]], Awaitable[tuple[Candidate, ...]]]


def _previous(run: Run) -> UUID | None:
    value = run.checkpoint.get("placement_device")
    return UUID(value) if isinstance(value, str) else None


def _step(run: Run) -> int:
    value = run.checkpoint.get("next_step", 0)
    if type(value) is not int or value < 0:
        raise ValueError("Invalid device job checkpoint")
    return value


class DeviceJobs:
    def __init__(
        self,
        tasks: TaskStore,
        service: TaskService,
        bots: BotStore,
        bridge: DeviceBridge,
        candidates: Candidates,
        access: DeviceAccessStore,
        permissions: ToolPermissions,
        clock: Clock,
        ids: IdSource,
        *,
        receiving: Callable[[UUID, int], bool] | None = None,
    ) -> None:
        self._tasks = tasks
        self._service = service
        self._bots = bots
        self._bridge = bridge
        self._candidates = candidates
        self._access = access
        self._permissions = permissions
        self._clock = clock
        self._ids = ids
        self._receiving = receiving

    def receiving(self, run: Run) -> bool:
        return self._receiving is not None and self._receiving(run.id, run.lease_epoch)

    async def _load(self, ctx: TenantContext, task: Task) -> DeviceJob | None:
        try:
            return DeviceJob.model_validate(await self._tasks.device_job(ctx, task.id))
        except ValidationError:
            return None

    async def plan(self, ctx: TenantContext, task: Task, run: Run) -> Choice:
        spec = await self._load(ctx, task)
        bot = await self._bots.get(ctx, task.bot_id)
        if spec is None or bot is None:
            return Choice(None, "forbidden")
        return await self._choose(ctx, task, run, bot, spec)

    async def _choose(
        self, ctx: TenantContext, task: Task, run: Run, bot: Bot, spec: DeviceJob
    ) -> Choice:
        previous = _previous(run)
        now = self._clock.now()
        permitted = []
        for device in spec.targets(bot):
            actions: list[ActionClass] = ["device.exec"]
            if spec.op == "compute.job":
                actions.append("job.launch")
            if previous is not None and device != previous:
                actions.append("job.move")
            if all(
                evaluate(
                    bot,
                    ActionRequest(
                        bot.id,
                        run.id,
                        action,
                        task.scope_id or bot.scope_id,
                        device,
                        tainted_by=run.tainted_by,
                    ),
                    now,
                ).result
                != "deny"
                for action in actions
            ):
                permitted.append(device)
        if not permitted or (spec.data_devices and set(permitted).isdisjoint(spec.data_devices)):
            return Choice(None, "forbidden")
        options = await self._candidates(ctx, tuple(permitted))
        if not any(
            d.owner_id == ctx.user_id
            and d.id in permitted
            and (not spec.data_devices or d.id in spec.data_devices)
            for d in options
        ):
            return Choice(None, "forbidden")
        choice = choose(
            ctx.user_id,
            bot,
            spec,
            options,
            self._clock.now(),
            previous=previous,
            at_checkpoint=_step(run) > 0 and not run.checkpoint.get("in_flight"),
        )

        if any(d.id == choice.device_id and d.remote for d in options):
            return replace(choice, remote=True)
        return choice

    async def connected(self, ctx: TenantContext, device: UUID) -> bool:
        return any(
            d.online and not d.remote and d.id == device and d.owner_id == ctx.user_id
            for d in await self._candidates(ctx, (device,))
        )

    async def _save(self, ctx: TenantContext, run: Run, state: JsonObject, count: int) -> Run:
        progress: JsonObject = {"completed": state["next_step"], "total": count}
        await self._tasks.checkpoint(ctx, run.id, state, progress, fence=(run, self._clock.now()))
        return replace(run, checkpoint=state)

    def _progress(self, ctx: TenantContext, run: Run, step: int, count: int) -> ProgressSink:
        last = -5

        async def update(percent: float) -> None:
            nonlocal last
            if percent - last < 5:
                return
            last = int(percent)
            # Only a successful result advances the cursor. The progress frame
            # and any descriptive text it may carry have no execution authority.
            await self._tasks.checkpoint(
                ctx,
                run.id,
                run.checkpoint,
                {"completed": step, "total": count, "step_percent": min(last, 99)},
                fence=(run, self._clock.now()),
            )

        return update

    async def _move(self, ctx: TenantContext, run: Run, change: Transition) -> None:
        await self._service.move(ctx, run.task_id, change, lease=run)

    async def execute(self, ctx: TenantContext, task: Task, run: Run) -> UUID | None:
        """The saved cursor advances only after a fenced, successful device reply."""
        spec = await self._load(ctx, task)
        if spec is None or _step(run) > len(spec.steps):
            await self._move(ctx, run, Transition("failed", error_code="device_plan_unavailable"))
            return None
        count = len(spec.steps)
        while (step := _step(run)) < count:
            bot = await self._bots.get(ctx, task.bot_id)
            if bot is None:
                await self._move(ctx, run, Transition("failed", error_code="bot_missing"))
                return None
            choice = await self._choose(ctx, task, run, bot, spec)
            if choice.reason in ("forbidden", "deadline"):
                await self._move(
                    ctx, run, Transition("failed", error_code=f"placement_{choice.reason}")
                )
                return None
            if choice.remote or run.device_id is None or choice.device_id != run.device_id:
                await self._move(
                    ctx, run, Transition("waiting", "device", "Waiting for an eligible device")
                )
                return None
            device = run.device_id
            args = spec.arguments(step)
            path = normal_path(spec.cwd)
            uncertain = run.checkpoint.get("in_flight") is True
            try:
                check = await self._permissions.job(
                    ToolContext(ctx, bot, task, run),
                    device,
                    spec.op,
                    args,
                    step,
                    count,
                    _previous(run),
                    uncertain,
                )
            except ToolError:
                await self._move(ctx, run, Transition("failed", error_code="placement_forbidden"))
                return None
            root = await self._access.use(ctx, device, "shell", path, bot.id, check.use)
            if root is None:
                review = check.review
                if spec.deadline and spec.deadline < review.expires_at:
                    review = replace(review, expires_at=spec.deadline)
                approval = await self._access.request(
                    ctx,
                    ApprovalDraft(
                        self._ids(),
                        device,
                        bot.id,
                        spec.op,
                        path,
                        task.id,
                        run.id,
                        {"fingerprint": check.use.fingerprint, "lease_epoch": run.lease_epoch},
                        review,
                    ),
                    self._clock.now(),
                )
                await self._save(
                    ctx,
                    run,
                    {**run.checkpoint, "approval_id": str(approval.id), "next_step": step},
                    count,
                )
                await self._move(
                    ctx, run, Transition("waiting", "approval", "Device step needs approval")
                )
                return approval.id

            # Commit intent first. Losing the response now requires a new, explicit approval.
            run = await self._save(
                ctx,
                run,
                {"next_step": step, "placement_device": str(device), "in_flight": True},
                count,
            )
            if not owns_run_lease(await self._tasks.get_run(ctx, run.id), run, self._clock.now()):
                raise RunNotFound
            wait = float(spec.timeout_s) + 5
            if spec.deadline:
                wait = min(wait, (spec.deadline - self._clock.now()).total_seconds())
            if wait <= 0:
                await self._move(ctx, run, Transition("failed", error_code="placement_deadline"))
                return None
            try:
                outcome = await self._bridge.invoke(
                    ctx,
                    device,
                    spec.op,
                    {**args, "allowed_root": root},
                    run_id=run.id,
                    lease_epoch=run.lease_epoch,
                    timeout_s=wait,
                    on_progress=self._progress(ctx, run, step, count),
                )
            except (DeviceOffline, TimeoutError):
                # Stop renewing. Recovery after expiry will retain the uncertain step.
                return None
            if not outcome.ok and outcome.error_code == "timeout":
                return None
            data = outcome.data
            if (
                not outcome.ok
                or not isinstance(data, dict)
                or data.get("timed_out") is not False
                or type(data.get("exit_code")) is not int
                or data["exit_code"] != 0
            ):
                await self._move(ctx, run, Transition("failed", error_code="device_step_failed"))
                return None
            run = await self._save(
                ctx, run, {"next_step": step + 1, "placement_device": str(device)}, count
            )

        await self._move(ctx, run, Transition("done", summary=f"{count} device steps completed"))
        return None
