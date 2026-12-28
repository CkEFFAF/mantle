"""Work that goes on without its bot: start it, end the turn, be woken when it is over (0011 §4.6).

A command left running holds no run, no lease and no place in the bot's queue. The bot is woken
with a new task on the same topic, so it keeps its agent session, and the user can talk to it in
the meantime. Several commands of one task wake it once, when the last is over or as soon as one
went wrong.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.background_protocol import (
    BACKGROUND_SOURCE,
    BackgroundCommand,
    BackgroundStore,
    Ending,
    Tracking,
)
from mantle.substrate.bots_protocol import BotStore
from mantle.substrate.conversations_protocol import (
    ConversationStore,
    MessageDraft,
    validate_content,
)
from mantle.substrate.research_automation_protocol import (
    OWNER_DECIDES,
    WRITES_COUNT,
    AutomationStore,
)
from mantle.substrate.research_protocol import ANALYSIS_RULE, EVIDENCE_FIRST
from mantle.substrate.run_limits_protocol import RunLimitStore
from mantle.substrate.tasks_protocol import (
    CONTINUES,
    HANDOFF_SOURCE,
    TEAM,
    TERMINAL,
    Task,
    TaskChanges,
    TaskDraft,
    TaskStore,
)
from mantle.substrate.teams_protocol import LATE_ID, root_of

from .device_notes import allowed
from .epochs import place, workdir
from .experiment_record import EXPERIMENT_SCHEMA, Recorder, Started, plan_of
from .followups import latest_of_topic
from .handoffs import RunTransaction
from .protocol import DeviceBridge, DeviceOffline, DeviceView
from .tools import DEVICE_JOB, Tool, ToolContext, ToolError, ToolResult

BACKGROUND = "background.v1"
"""A client that keeps commands running on its own and reports their end."""
BACKGROUND_SDK = "background.sdk.v1"
"""A client that hands on what a script logs with the SDK (0023 §5)."""
PATIENCE = "shell.patience.v1"
"""A client that lets a command go on by itself when it outlasts the call that waits for it."""
PATIENCE_S = 120
"""How long a bot waits for a command. Waking it later costs a fresh look at the topic, so what
takes a minute is waited for (0011 §4.6)."""
STARTED = (
    "It runs on its own now and you are woken in this chat when it is over, with its exit code. "
    f"Do not wait, sleep or poll for it. {DEVICE_JOB} shows its log or stops it. Do what else can "
    "be done now, then end your turn: say in a line or two what runs and when you expect it."
)
RECORDS_WAIT = timedelta(minutes=2)
"""A bot woken before the last numbers arrived would think there are none."""
ASK_EVERY = timedelta(minutes=10)
GRACE_S = 60
"""How long a script that uses the SDK may take to save its state when it is stopped."""
ANALYSE = (
    "这次停下来是为了分析。先用 research.read run:运行号 读曲线和事件，和父变体、基线比同一轮和各自最好的一轮；"
    "判断是过拟合、没收敛还是方向不对，说明依据是哪几个指标、哪几轮。把结论写进这个变体"
    "（research.variant.update 的 result_summary、analysis 和 decision），再给用户两三句结论和下一步建议，值得留下的发现也在这里提。"
    "新的训练等用户同意再开。\n" + EVIDENCE_FIRST + "\n" + ANALYSIS_RULE
)
"""What a bot does with a run that was stopped to be looked at (0024 §3)."""
COMPARE = (
    "其中有实验：用 research.read 读它的变体。预期是否符合由服务器判定，不用重复；你要弄清的是为什么。"
    "用 research.variant.update 写 result_summary（结论）、analysis 和 decision。"
    "「还缺」里列出的一并补上，补不了的说明原因。\n" + EVIDENCE_FIRST + "\n" + ANALYSIS_RULE
)
"""What is owed after an experiment has run (0025 §5)."""
LOOK = (
    "是实验的话，用 research.read run:运行号 看验证指标的曲线：已经过拟合、收敛或长时间没有更好，就停掉，"
    "不要占着 GPU 跑完；停下后会再叫醒你分析结果。还在变好就让它继续，并说明依据。"
)
LIMITED = "今天自动接着做的次数或预算已用完，没有叫醒 Bot。回复一句就能让它接着做。"
_OUTCOME = {
    "done": "成功",
    "failed": "失败",
    "stopped": "被停止",
    "lost": "中断（设备重启或进程消失）",
}


def ending_of(state: Mapping[str, JsonValue]) -> Ending | None:
    """What a device says about one command. ``None`` while it runs."""
    kind = state.get("state")
    if kind not in ("ended", "lost"):
        return None
    code = state.get("exit_code")
    exit_code = code if type(code) is int and -(2**31) <= code < 2**31 else None
    raw = state.get("log_tail")
    tail = raw.replace("\x00", "\ufffd") if isinstance(raw, str) else None
    if state.get("stopped") is True:
        return Ending("stopped", exit_code, tail)
    if kind == "lost" or exit_code is None:
        return Ending("lost", None, tail)
    return Ending("done" if exit_code == 0 else "failed", exit_code, tail)


@dataclass(frozen=True, slots=True)
class Wake:
    over: tuple[BackgroundCommand, ...] = ()
    """Ended, and the bot does not know."""
    late: tuple[BackgroundCommand, ...] = ()
    """Still running, much longer than the bot expected."""
    asks: tuple[BackgroundCommand, ...] = ()
    """Still running, and the script wants something judged (0023 §5)."""
    start: bool = True
    """``False``: only note them as told. The user stopped the work they belong to."""


def wake_for(rows: Sequence[BackgroundCommand], task: Task | None, now: datetime) -> Wake | None:
    """What to do about the open commands of one task, if anything can be done yet."""
    over = tuple(row for row in rows if row.status != "running" and row.told_at is None)
    if task is None or task.status == "cancelled" or task.conversation_id is None:
        return Wake(over, start=False) if over else None
    if task.status not in TERMINAL:
        return None  # The bot is still at it, and may look by itself.
    if any(row.records_open and now - (row.ended_at or now) < RECORDS_WAIT for row in over):
        return None
    running = [row for row in rows if row.status == "running"]
    if over and (not running or any(row.status != "done" for row in over)):
        return Wake(over)
    asks = tuple(
        row
        for row in running
        if row.asking and (row.asked_at is None or now - row.asked_at >= ASK_EVERY)
    )
    if asks:
        return Wake(asks=asks)
    late = tuple(row for row in running if row.overdue(now))
    return Wake(late=late) if late else None


def lasted(span: timedelta) -> str:
    minutes, seconds = divmod(max(0, round(span.total_seconds())), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} 小时 {minutes} 分"
    return f"{minutes} 分 {seconds} 秒" if minutes else f"{seconds} 秒"


def _course(row: BackgroundCommand) -> str:
    if row.trend is None or not row.after_best:
        return ""
    return (
        f"，{row.trend_metric} 在第 {row.best_step} 步最好（{row.best_value:.4g}），"
        f"之后 {row.after_best} 次验证没有超过"
    )


def _line(row: BackgroundCommand, devices: Mapping[UUID, str], now: datetime) -> str:
    device = devices.get(row.device_id, "设备")
    if row.gpus:
        device += f"，GPU {'、'.join(map(str, row.gpus))}"
    span = lasted((row.ended_at or now) - row.started_at)
    if row.status == "running":
        said = lasted(row.expected)
        return f"- {row.label}（{device}）：已跑 {span}，当初预计 {said}{_course(row)}（{row.id}）"
    code = "" if row.exit_code is None else f"，退出码 {row.exit_code}"
    who = {"user": "，是用户停的", "rule": "，验证指标变差后自动停的"}.get(row.stopped_by or "", "")
    told = ""
    if row.run_id is not None:
        told = (
            f"，代码登记了 {row.points} 个指标数据（research.read run:{row.run_id}）"
            if row.points
            else "，代码没有登记任何指标"
        )
    return f"- {row.label}（{device}）：{_OUTCOME[row.status]}{code}，用时 {span}{who}{told}{_course(row)}（{row.id}）"


def wake_text(
    wake: Wake,
    running: Sequence[BackgroundCommand],
    devices: Mapping[UUID, str],
    now: datetime,
) -> str:
    """Written by Mantle. The log is outside text, so the bot reads it with its tool."""
    if wake.late:
        lines = ["【后台命令比预计慢很多】", *(_line(row, devices, now) for row in wake.late)]
        return "\n".join(
            [
                *lines,
                f"用 {DEVICE_JOB} 看日志，判断是正常还是卡住。正常就告诉用户新的预计时间，然后结束这一轮，"
                "结束时仍会叫醒你；卡住就停掉并说明原因。",
            ]
        )
    if wake.asks and not any(row.asks for row in wake.asks):
        return "\n".join(
            [
                "【验证指标不再变好】",
                *(_line(row, devices, now) for row in wake.asks),
                "用 research.read run:运行号 看曲线，判断是过拟合、已经收敛还是正常波动，把结论和建议告诉"
                "用户。继续跑没有意义就停掉。训练还在继续，结束时仍会叫醒你。",
            ]
        )
    if wake.asks:
        return "\n".join(
            [
                "【训练代码请你判断】",
                *(_line(row, devices, now) for row in wake.asks),
                f"用 {DEVICE_JOB}（action=log）看它写了什么和日志，做出判断并告诉用户；需要停就停掉。"
                + (LOOK if any(row.run_id for row in wake.asks) else ""),
                "训练还在继续，结束时仍会叫醒你。",
            ]
        )
    lines = ["【后台命令已结束】", *(_line(row, devices, now) for row in wake.over)]
    if running:
        lines += ["还在跑：", *(_line(row, devices, now) for row in running if row.expected_s)]
        lines += [f"- {row.label}（{row.id}）" for row in running if not row.expected_s]
    if any(row.analysing for row in wake.over):
        lines.append(ANALYSE)
        return "\n".join(lines)
    if any(row.variant_id is not None and row.status == "done" for row in wake.over):
        lines.append(COMPARE)
    stopped = any(row.stopped_by == "user" for row in wake.over)
    lines.append(
        f"用 {DEVICE_JOB} 看日志，接着做原来的事。"
        + ("用户停掉的不要自己重新开跑，先问。" if stopped else "")
    )
    return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class BackgroundWakes:
    """Starts the bot again where it stopped. Repeated and parallel calls wake it once."""

    store: BackgroundStore
    tasks: TaskStore
    bots: BotStore
    conversations: ConversationStore
    clock: Clock
    ids: IdSource
    transaction: RunTransaction
    allowed: Callable[[TenantContext, UUID, datetime], Awaitable[bool]]
    """Whether the bot's budget still lets it start work by itself."""
    limits: RunLimitStore
    automation: AutomationStore | None = None

    async def settle(
        self, ctx: TenantContext, rows: Sequence[BackgroundCommand], devices: Mapping[UUID, str]
    ) -> int:
        """Wake every bot whose commands are over. Returns how many were started."""
        groups: dict[UUID, list[BackgroundCommand]] = {}
        for row in rows:
            groups.setdefault(row.task_id, []).append(row)
        started = 0
        for task_id, own in groups.items():
            task = await self.tasks.get(ctx, task_id)
            wake = wake_for(own, task, self.clock.now())
            if wake is None:
                continue
            if task is None or not wake.start:
                await self.store.tell(ctx, [row.id for row in wake.over], self.clock.now())
                continue
            started += await self._wake(ctx, task, wake, own, devices)
        return started

    async def _wake(
        self,
        ctx: TenantContext,
        task: Task,
        wake: Wake,
        own: Sequence[BackgroundCommand],
        devices: Mapping[UUID, str],
    ) -> bool:
        now, key, message_id = self.clock.now(), self.ids(), self.ids()
        assert task.conversation_id is not None
        chat = await self.conversations.get(ctx, task.conversation_id)
        bot = await self.bots.get(ctx, task.bot_id)
        able = (
            chat is not None
            and chat.archived_at is None
            and bot is not None
            and bot.status == "active"
            and bot.id in chat.bot_ids
        )
        limited = able and not await self.allowed(ctx, task.bot_id, now)
        shown = (*wake.late, *wake.asks)
        running = [row for row in own if row.status == "running" and row not in shown]
        text = wake_text(wake, running, devices, now)
        if self.automation is not None and any(row.run_id for row in (*wake.over, *wake.asks)):
            if (await self.automation.get(ctx)).high:
                text += "\n" + WRITES_COUNT + OWNER_DECIDES
        topic = await latest_of_topic(self.tasks, ctx, task)
        # Work another bot asked for goes back to it with the task that finishes it. In a team
        # the parts are followed through their parents instead (0022).
        handed = task.created_by.get("source") == HANDOFF_SOURCE and TEAM not in task.created_by
        created_by: JsonObject = {
            **(
                {k: v for k, v in task.created_by.items() if k != LATE_ID}
                if handed
                else {
                    "kind": "user",
                    "id": str(ctx.user_id),
                    "message_id": str(message_id),
                    "source": BACKGROUND_SOURCE,
                    "trust": "internal",
                    **({TEAM: task.created_by[TEAM]} if TEAM in task.created_by else {}),
                    # In a team everything names the lead's first task.
                    **(
                        {"root": str(root_of(task))}
                        if "root" in task.created_by or TEAM in task.created_by
                        else {}
                    ),
                }
            ),
            CONTINUES: str(topic.id),
        }
        if handed:
            # Preserve the handoff source so that the result still goes back to its caller.
            created_by["background_wake"] = True
        async with self.transaction(ctx) as work:
            if able and not limited:
                used = await self.store.wakes(
                    ctx, task.bot_id, now - timedelta(hours=24), work=work
                )
                limited = used >= (await self.limits.get(ctx, work=work)).wakes
            start = key if able and not limited else None
            if wake.over:
                ids = [row.id for row in wake.over]
                fresh = bool(await self.store.tell(ctx, ids, now, wake=start, work=work))
            else:
                fresh = False
                for row in wake.late:
                    fresh |= await self.store.checked(ctx, row.id, now, work=work)
                for row in wake.asks:
                    fresh |= await self.store.asked(ctx, row.id, now, work=work)
            if not fresh or not able:
                return False
            if limited:
                notice = text.split("\n用 ", 1)[0] + "\n" + LIMITED
                content, plain = validate_content(
                    [{"type": "notice", "level": "info", "text": notice[:2000]}]
                )
                await self.conversations.post(
                    ctx,
                    MessageDraft(
                        message_id,
                        task.conversation_id,
                        "system",
                        None,
                        "system",
                        content,
                        plain,
                    ),
                    now,
                    work=work,
                )
                return False
            made = await self.tasks.create(
                ctx,
                TaskDraft(
                    key,
                    task.bot_id,
                    (f"接着做：{task.title.removeprefix('接着做：')}")[:200],
                    created_by,
                    text,
                    scope_id=task.scope_id,
                    conversation_id=task.conversation_id,
                    parent_id=task.parent_id if handed else task.id,
                ),
                now,
                work=work,
            )
            if (report := task.progress.get("report")) is not None:
                # The steps are those of the whole work, so the card goes on where it stood.
                await self.tasks.update(
                    ctx,
                    key,
                    TaskChanges(progress={"report": report}),
                    made.version,
                    now,
                    work=work,
                )
            if not handed:
                content, plain = validate_content([{"type": "text", "text": text[:4000]}])
                await self.conversations.post(
                    ctx,
                    MessageDraft(
                        message_id,
                        task.conversation_id,
                        "user",
                        ctx.user_id,
                        "user",
                        content,
                        plain,
                        trust="internal",
                    ),
                    now,
                    work=work,
                )
                await self.conversations.assign_task(ctx, message_id, key, work=work)
        return True


def build_job_tool(
    *,
    bridge: DeviceBridge,
    store: BackgroundStore,
    clock: Clock,
    recorder: Recorder | None = None,
) -> Tool:
    async def record(
        call: ToolContext, row: BackgroundCommand, device: DeviceView, raw: JsonValue
    ) -> ToolResult:
        """Write the record of an experiment that was started without one."""
        scope = recorder.project(call) if recorder else None
        if recorder is None or scope is None or scope != row.scope_id:
            raise ToolError("Only the project it runs in keeps its experiment record")
        if raw is None:
            raise ToolError("Say which experiment this is, in experiment")
        plan = plan_of(raw)
        ref = ""
        if row.run_id is None:
            await recorder.check(call, scope, plan)

            # The code may have changed since the start, so it is not claimed to be what runs.
            made = await recorder.record(
                call,
                scope,
                plan,
                Started(
                    row.label,
                    row.command,
                    row.cwd,
                    device,
                    row.started_at,
                    gpus=row.gpus,
                    gpu_name=row.gpu_name,
                ),
            )
            ref = f"Recorded as {made.ref}, run {made.run_id}. "
            await store.track(
                call.tenant, row.id, Tracking(variant_id=made.variant_id, run_id=made.run_id)
            )
            if row.status != "running":
                await recorder.over(call, made.run_id, row.status)
                return ToolResult(
                    ref + "It is over, so only what it wrote is left. When there is a file with "
                    f"its metrics, load it there: mantle device sdk import FILE --run {made.run_id}"
                )
        await store.track(
            call.tenant,
            row.id,
            Tracking(
                log_path=place(workdir(row.command, row.cwd), plan.log) if plan.log else None,
                epochs=plan.epochs,
            ),
        )
        return ToolResult(ref + "Its epoch is read from its log every minute.")

    async def look(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        ctx, now = call.tenant, clock.now()
        devices = {d.id: d for d in allowed(call.bot, list(await bridge.devices(ctx)))}
        names = {key: d.name for key, d in devices.items()}
        if args["action"] == "list":
            rows = await store.of_bot(ctx, call.bot.id)
            # It sees here that they are over, so they need not wake it again.
            over = [r.id for r in rows if r.task_id == call.task.id and r.status != "running"]
            if over:
                await store.tell(ctx, over, now)
            return ToolResult(
                "\n".join(f"{_line(row, names, now)[:-1]}，{row.status}）" for row in rows)
                or "You have no background commands.",
                trust="untrusted" if rows else "internal",
                references=tuple(dict.fromkeys(f"device:{row.device_id}" for row in rows)),
            )
        try:
            row = await store.get(ctx, UUID(str(args.get("id"))))
        except ValueError:
            raise ToolError("Give the id of the background command") from None
        if row is None or row.bot_id != call.bot.id or row.device_id not in devices:
            raise ToolError("No such background command of yours")
        if args["action"] == "record":
            return await record(call, row, devices[row.device_id], args.get("experiment"))
        stop = args["action"] == "stop"
        if stop and row.status != "running":
            raise ToolError("It is already over")
        if stop:
            # An experiment ended early still owes its analysis (0024 §3).
            await store.stopping(ctx, row.id, "bot", analyse=row.run_id is not None)
        text, state = row.log_tail or "", dict[str, JsonValue]()
        device = devices[row.device_id]
        if device.online:
            try:
                outcome = await bridge.invoke(
                    ctx,
                    device.id,
                    "background.stop" if stop else "background.look",
                    {"id": str(row.id), **({"grace_s": GRACE_S} if stop else {})},
                    run_id=call.run.id,
                    timeout_s=30,
                )
            except DeviceOffline:
                outcome = None
            if outcome is not None and outcome.ok and isinstance(outcome.data, dict):
                state = outcome.data
                text = str(state.get("log_tail") or text)
        if stop and not state:
            raise ToolError(f"{device.name} did not answer, so it may still run")
        if row.status == "running" and (ending := ending_of(state)):
            row = await store.finish(ctx, row.id, ending, now) or row
        if row.status != "running":
            # It knows now, so nothing has to wake it.
            await store.tell(ctx, (row.id,), now)
        if row.asking:
            await store.asked(ctx, row.id, now)
        if row.asks:
            text = "\n".join(["Its script asks you:", *(f"- {a}" for a in row.asks), "", text])
        if state.get("stopping_until"):
            text = f"It was asked to save its state and is ended within {GRACE_S} s.\n" + text
        if row.log_path:
            text += f"\n--- it writes to {row.log_path}; read that with device.read"
        return ToolResult(
            f"{_line(row, names, now)}\n--- log (tail)\n{text}",
            trust="untrusted",
            references=(f"device:{row.device_id}",),
        )

    return Tool(
        DEVICE_JOB,
        "Your commands started with device.run and background=true: list them, read the end of "
        "one's log, or stop it (a script that uses mantle_sdk saves its state first). You are "
        "woken when they end, so do not use this to wait."
        + (
            " action=record with experiment writes the experiment record of a training that "
            "has none, or corrects where its log is and how many epochs it has."
            if recorder
            else ""
        ),
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list", "log", "stop", *(["record"] if recorder else [])],
                },
                "id": {"type": "string", "minLength": 36, "maxLength": 36},
                **({"experiment": EXPERIMENT_SCHEMA} if recorder else {}),
            },
            "required": ["action"],
            "additionalProperties": False,
        },
        "read",
        look,
        timeout_s=40,
    )
