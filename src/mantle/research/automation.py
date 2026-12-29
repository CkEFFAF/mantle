"""What goes on by itself at the high level (0026): a bot completes the record of a run nobody
waits for, and another checks the day at night. Both are ordinary tasks in a chat of the project.
"""

from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_protocol import Bot, BotStore
from mantle.substrate.conversations_protocol import (
    Conversation,
    ConversationDraft,
    ConversationStore,
    MessageDraft,
)
from mantle.substrate.duties_protocol import DIAGNOSE, DutyStore
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.research_automation_protocol import (
    AUTOMATION_SOURCE,
    OWNER_DECIDES,
    WRITES_COUNT,
    AutoChange,
    Automation,
    AutomationStore,
    EndedRun,
    WorkKind,
    WorkOutcome,
)
from mantle.substrate.research_protocol import ANALYSIS_RULE, EVIDENCE_FIRST
from mantle.substrate.research_weekly_protocol import Issue
from mantle.substrate.run_limits_protocol import RunLimitStore
from mantle.substrate.tasks_protocol import TEAM, TaskDraft, TaskStore

from .planning import HOW, REPLAN
from .weekly import Weeklies, due

NATIVE: JsonObject = {"kind": "native"}
SETTLES = timedelta(minutes=2)
"""The last numbers of a run may still be on their way when it ends."""
CATCH_UP = timedelta(hours=24)
"""How far back a server that was away looks for runs that ended."""
LATE = timedelta(hours=12)
"""A night check that could not start in time is still worth it for this long."""
_ENDS = {
    "finished": "完成",
    "failed": "失败",
    "crashed": "崩溃",
    "stopped_by_user": "手动停止",
    "stopped_by_rule": "止损停止",
    "stopped_by_bot": "Bot 停止",
}
_FIELDS = {
    "title": "标题",
    "name": "标题",
    "change_summary": "改动说明",
    "result_summary": "结果",
    "analysis": "分析",
    "summary": "摘要",
    "text": "正文",
}
IDLE_AGAIN = timedelta(hours=6)


def is_claude(bot: Bot) -> bool:
    return (
        bot.runtime.get("kind") in ("acp", "local_agent")
        and "claude" in str(bot.runtime.get("agent", "")).lower()
    )


def night(now: datetime, zone: str, minute: int) -> tuple[date, datetime, datetime]:
    """The latest check that was due: the day it is about, and the time it covers. A check before
    noon is about the day before."""
    where = ZoneInfo(zone)
    at = time(minute // 60, minute % 60)

    def due(day: date) -> datetime:
        return datetime.combine(day, at, where).astimezone(UTC)

    day = now.astimezone(where).date()
    if due(day) > now:
        day -= timedelta(days=1)
    about = day - timedelta(days=1) if minute < 720 else day
    return about, due(day - timedelta(days=1)), due(day)


def _run(run: EndedRun) -> str:
    return f"- {run.ref}：{_ENDS.get(run.end_reason, run.end_reason)}（research.read run:{run.id}）"


def analysis_text(runs: list[EndedRun]) -> str:
    return "\n".join(
        [
            "【实验跑完了】",
            *map(_run, runs),
            "用 research.read 读每个运行和它的变体。预期是否符合由服务器判定，不用重复；你要弄清的是为什么。"
            "用 research.variant.update 写 result_summary（结论）和 analysis；「还缺」里能补的一并补上。"
            "失败或崩溃的只写清原因，不写 analysis。",
            EVIDENCE_FIRST,
            ANALYSIS_RULE,
            WRITES_COUNT + OWNER_DECIDES,
            REPLAN,
            "最后给用户两三句结论。",
        ]
    )


def review_text(
    about: date, runs: list[EndedRun], changes: list[AutoChange], names: dict[UUID, str]
) -> str:
    """Names what to read, never what was written: that is another bot's text."""
    lines = [f"【每日复核 {about:%Y-%m-%d}】"]
    if runs:
        lines += [f"这一天结束的实验（{len(runs)}）：", *map(_run, runs)]
    if changes:
        lines += [
            f"其他 Bot 自动写入、用户还没看过的改动（{len(changes)}）：",
            *(
                f"- {row.target}：{'、'.join(_FIELDS.get(f, f) for f in row.fields)}"
                f"（{names.get(row.bot_id, 'Bot')}）"
                for row in changes
            ),
        ]
    return "\n".join(
        [
            *lines,
            "逐条用 research.read 读原文和运行数据，核对四件事：数字和运行里登记的是否一致；结论有没有依据，"
            "有没有把单个种子的波动当成提升；该写的有没有漏；分析是在说明原因，还是只把指标又念了一遍，"
            "优点和缺点的来源站不站得住、把握标得对不对。错的直接改对，缺的补全，写得含糊的改清楚，"
            "没有问题的不要动。",
            ANALYSIS_RULE,
            WRITES_COUNT + OWNER_DECIDES,
            "最后给用户一份简短汇报：今天的实验说明了什么，你改了哪些地方、为什么，有哪些要用户拿主意。",
        ]
    )


@dataclass(frozen=True, slots=True)
class Look:
    """A training somebody should have a look at while it runs."""

    run_id: UUID
    ref: str
    key: str
    """What it is looked at for; each is told once."""
    why: str
    place: str = ""
    """How far it is, such as ``第 40/100 轮``."""
    submitted_by: JsonObject = field(default_factory=dict)


def course_text(course: JsonObject) -> str:
    return (
        f"{course['metric']} 在第 {course['best_step']} 步最好（{float(str(course['best_value'])):.4g}），"
        f"之后 {course['after_best']} 次验证没有超过"
    )


@dataclass(frozen=True, slots=True)
class Unplanned:
    """A waiting run without a word on how it uses a machine."""

    item_id: UUID
    submitted_by: JsonObject = field(default_factory=dict)


def plan_text(count: int) -> str:
    return "\n".join(
        [
            f"【规划队列资源】有 {count} 个排队的实验还没有定怎么用机器。",
            "先用 research.queue 看设备余量、正在跑的实验实际占用和每个排队项的命令，"
            "再逐个用 research.queue.plan 定下来，reason 写依据。",
            HOW,
            "你自己判断，不用问用户。只定资源，不改顺序，不增减实验，也不要停正在跑的。",
            "最后用两三句话告诉用户怎么安排的、为什么。",
        ]
    )


def idle_text(names: list[str], waiting: int) -> str:
    where = "、".join(names)
    if waiting:
        todo = [
            f"还有 {waiting} 个实验在排队，但它们的代码只在别的设备上准备好了，所以去不了。",
            "用 research.queue 看是哪些。按队列顺序，把前面几个需要的代码和数据同步到空着的设备，在那里做一次自检，"
            "通过后用 research.queue.plan 的 ready_on 和 workdir 登记，它就会自己开跑。",
            "数据太大、环境不同等搬不过去的，不要硬搬，说明原因。不改顺序，不增减实验，不动正在跑的。",
        ]
    else:
        todo = [
            "队列里没有实验在等。",
            "看最近完成的实验结果，挑两三个最值得接着跑的，写清为什么、和谁比、要跑多久，请用户选。"
            "不要自己加进队列。",
        ]
    return "\n".join(
        [f"【有卡空着】{where} 已经空了十分钟以上。", *todo, "最后用两三句话告诉用户做了什么。"]
    )


def look_text(looks: list[Look], *, high: bool) -> str:
    return "\n".join(
        [
            "【训练中途看一眼】",
            *(
                f"- {row.ref}{'：' + row.place if row.place else ''}，{row.why}"
                f"（research.read run:{row.run_id}）"
                for row in looks
            ),
            "训练还在占着 GPU，请逐个判断还值不值得跑：用 research.read 看验证指标的曲线，和父变体、基线比各自最好的一轮。",
            "还在变好就让它继续，说明依据。已经过拟合、收敛或长时间没有更好，就用 "
            " research.run.stop 停掉（run_id 是上面的运行号，reason 写依据），"
            "把 GPU 让出来；你没有这个工具时，在回复里请用户停。",
            "途中的数字曲线里已经有，不要写进记录；结论和分析等训练停下后再写。",
            (WRITES_COUNT if high else "") + OWNER_DECIDES,
            "最后给用户两三句结论：哪个停、哪个继续、为什么。",
        ]
    )


@dataclass(frozen=True, slots=True)
class Writers:
    """Who writes which part of the weekly report. The one that leads does what is left over."""

    lead: Bot
    experiments: Bot
    figures: Bot
    findings: Bot
    checker: Bot | None

    @property
    def all(self) -> list[Bot]:
        found = [self.lead, self.experiments, self.figures, self.findings]
        found += [self.checker] if self.checker else []
        return list({bot.id: bot for bot in found}.values())


def writers(members: list[Bot], reviewer: Bot | None) -> Writers | None:
    """By what each bot is for, not by its name. The reviewer only checks, so that nobody marks
    their own work, unless there is nobody else."""

    def of(role: str) -> Bot | None:
        fit = [b for b in workers if b.role.split("@")[0] == role]
        return next(iter(sorted(fit, key=lambda b: b.runtime != NATIVE)), None)

    workers = [b for b in members if reviewer is None or b.id != reviewer.id] or members
    lead = of("research") or of("lab") or next(iter(workers), None)
    if lead is None:
        return None
    checker = reviewer if reviewer is not None and reviewer.id != lead.id else None
    return Writers(lead, of("lab") or lead, of("coding") or lead, of("library") or lead, checker)


# Nobody is there to answer a question at that hour, and one that waits holds up the whole report.
_WEEKLY_TOOLS = (
    "要的都在项目档案里：只用 research 开头的工具，不在设备上跑命令、不读设备上的文件；"
    "档案里查不到的按已有记录写，不猜。"
)


def weekly_text(issue: Issue, who: Writers, zone: str) -> str:
    where = ZoneInfo(zone)
    start, end = issue.period_start.astimezone(where), issue.period_end.astimezone(where)
    parts = [
        (who.experiments, "experiments",
         "挑 3 到 5 个最值得看的实验，每个写清为什么做、怎么设计、结果说明什么；没涨分的只留指出了方向的。"
         "先用 research.read 读实验记录和分析"),
        (who.figures, "figures",
         "给候选里排最前、方法上有新东西的 1 到 3 个实验各画一张框架图，标出新加的部分。"
         "先用 research.read 读变体说明、核心代码和设计，用 research.codebase 看模型结构，再画"),
        (who.findings, "findings",
         "从这周的发现里挑最多 6 条最重要的，写发现、现象或问题本身和它意味着什么"),
        (who.findings, "paper", "论文草稿这周改了什么、还缺什么；research.weekly 带上 doc 可以读正文"),
    ]  # fmt: skip
    lines = [
        f"【周报 {start:%m-%d %H:%M} 至 {end:%m-%d %H:%M}】写好直接显示在周报面板。",
        "先用 research.weekly 看候选、数字和标准，再用 research.weekly.write 写自己那部分。数字、对比图、表格由服务器填。",
        "research.weekly 里标着已写好的部分是上一次写的，还对就留着，不用重写。分工：",
        *(
            f"- {bot.name}{'（你自己）' if bot.id == who.lead.id else f'（@{bot.slug}）'}：{part}。{what}。"
            for bot, part, what in parts
        ),
        _WEEKLY_TOOLS,
        "这几部分都由你写，不交给别人：先补还没写的，再通读一遍，重复的删，互相矛盾的查清。"
        if len(who.all) == 1
        else "你牵头：这一轮就把别人的部分用 bots.handoff 全部交出去，原样带上上面对应的那句、两个工具名，"
        f"和「{_WEEKLY_TOOLS}报进度时只写进度，不改任务的标题和说明」；同一个 Bot 的几部分一次交。"
        "都交回后用 research.weekly 通读：重复的删，互相矛盾的查清，没写成的自己补上。",
        "然后写 summary：headline 用一句话说这周最重要的进展，points 最多三条，next 是下周最该做的事和原因。",
    ]
    if who.checker is not None:
        lines.append(
            f"summary 写好后，再交给 {who.checker.name}（@{who.checker.slug}）核对一遍：选得对不对、原因站不站得住、"
            "图和代码是否一致，有错直接用 research.weekly.write 改。它不在线就不等。"
        )
    lines += [
        "报进度时只写进度，不改任务的标题和说明。只写周报，不改实验记录。" + OWNER_DECIDES,
        "最后用两三句话告诉用户这周的重点，请他打开周报面板看。",
    ]
    return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class Team:
    analyst: Bot | None
    reviewer: Bot | None


@dataclass(frozen=True, slots=True)
class Automations:
    store: AutomationStore
    bots: BotStore
    duties: DutyStore
    conversations: ConversationStore
    tasks: TaskStore
    limits: RunLimitStore
    clock: Clock
    ids: IdSource
    transaction: Callable[[TenantContext], AbstractAsyncContextManager[UnitOfWork]]
    allowed: Callable[[TenantContext, UUID, datetime], Awaitable[bool]]
    """Whether the bot's budget still lets it start work by itself."""
    weeklies: Weeklies | None = None

    async def teams(
        self, ctx: TenantContext, said: Automation, *, scope: str | None = None
    ) -> dict[str, Team]:
        """Resolve the selected project or all research projects from one roster and duty list."""
        projects: dict[str, list[Bot]] = {}
        for bot in await self.bots.list_bots(ctx):
            for project in bot.projects:
                if scope is not None and project != scope:
                    continue
                if scope is None and "/domain:research/project:" not in project:
                    continue
                members = projects.setdefault(project, [])
                if bot.status == "active":
                    members.append(bot)
        assigned = None
        if projects and said.analyst_id is None:
            assigned = (await self.duties.assignments(ctx)).get(DIAGNOSE)
        return {key: self._team(said, bots, assigned) for key, bots in projects.items()}

    async def team(self, ctx: TenantContext, said: Automation, scope: str) -> Team:
        return (await self.teams(ctx, said, scope=scope)).get(scope, Team(None, None))

    @staticmethod
    def _team(said: Automation, members: list[Bot], assigned: UUID | None) -> Team:
        """A bot the owner chose that is not in the project does nothing."""
        by_id = {bot.id: bot for bot in members}
        if said.reviewer_id is not None:
            reviewer = by_id.get(said.reviewer_id)
        else:
            reviewer = next((bot for bot in members if is_claude(bot)), None)
        if said.analyst_id is not None:
            return Team(by_id.get(said.analyst_id), reviewer)
        analyst = by_id.get(assigned) if assigned else None
        if analyst is None:
            # Two pairs of eyes: the one that checks at night is the last choice.
            others = [bot for bot in members if not is_claude(bot)]
            others.sort(key=lambda b: (not b.role.startswith("lab@"), b.runtime != NATIVE))
            analyst = next(iter(others), reviewer)
        return Team(analyst, reviewer)

    async def tick(self, ctx: TenantContext, scope: str, zone: str) -> int:
        """One project. Repeated and parallel calls start everything once."""
        said = await self.store.get(ctx)
        if not said.high or said.since is None:
            return 0
        team = await self.team(ctx, said, scope)
        started = 0
        if team.analyst is not None:
            started += await self._analyse(ctx, said.since, scope, team.analyst)
        if team.reviewer is not None:
            started += await self._review(ctx, said, scope, zone, team.reviewer)
        started += await self._weekly(ctx, said, scope, zone)
        return started

    async def _weekly(self, ctx: TenantContext, said: Automation, scope: str, zone: str) -> bool:
        """The report of the week that just ended, once. Unlike a nightly check it is worth
        waiting for: while the bots have used up their wakes, it is tried again."""
        if self.weeklies is None or said.weekly_day is None or said.since is None:
            return False
        now = self.clock.now()
        end, start, _ = due(now, said.zone or zone, said.weekly_day, said.weekly_at)
        if end <= said.since or now - end > LATE:
            return False
        key = f"{end.astimezone(ZoneInfo(said.zone or zone)):%Y-%m-%d}"
        done = await self.store.recent(ctx, kind="weekly", since=end)
        told = {row.key: row.outcome for row in done if row.scope_id == scope}
        if key in told:
            # Bots can get stuck on a question or a failing model: twice more, not for ever.
            last = await self._unfinished(ctx, scope, end)
            again = next((k for n in (2, 3) if (k := f"{key}:{n}") not in told), None)
            if told[key] != "sent" or again is None or last is None:
                return False
            if self.weeklies.state(last) != "stalled":
                return False
            key = again
        issue = await self.weeklies.draft(ctx, scope, start, end)
        if not issue.data["picks"] and not issue.data["findings"]:
            await self._claim(ctx, scope, "weekly", [key], "empty", None, now)
            return False
        return await self._write(ctx, said, scope, zone, issue, key)

    async def _unfinished(self, ctx: TenantContext, scope: str, end: datetime) -> Issue | None:
        assert self.weeklies is not None
        rows = await self.weeklies.store.issues(ctx, scope)
        return next((r for r in rows if r.period_end == end and r.done_at is None), None)

    async def write_now(self, ctx: TenantContext, scope: str, zone: str) -> tuple[Issue, bool]:
        """What the owner asks for: the last report while it is not finished, else the week so
        far. Says whether bots are at it."""
        assert self.weeklies is not None
        said, now = await self.store.get(ctx), self.clock.now()
        zone = said.zone or zone
        day = 1 if said.weekly_day is None else said.weekly_day
        start, before, end = due(now, zone, day, said.weekly_at)
        if await self._unfinished(ctx, scope, start) is not None:
            start, end = before, start
        issue = await self.weeklies.draft(ctx, scope, start, end)
        if self.weeklies.state(issue) == "writing":
            return issue, True
        if not issue.data["picks"] and not issue.data["findings"]:
            return issue, False
        sent = await self._write(ctx, said, scope, zone, issue, f"now:{now:%y%m%d%H%M%S}")
        return await self.weeklies.store.get(ctx, issue.id), sent

    async def _write(
        self, ctx: TenantContext, said: Automation, scope: str, zone: str, issue: Issue, key: str
    ) -> bool:
        weeklies = self.weeklies
        assert weeklies is not None
        members = [
            b
            for b in await self.bots.list_bots(ctx)
            if scope in b.projects and b.status == "active"
        ]
        who = writers(members, (await self.team(ctx, said, scope)).reviewer)
        group = who.all if who is not None else []
        if who is not None and weeklies.state(issue) == "stalled":
            # Someone in the group did not get done: the one that leads finishes it alone.
            who = Writers(who.lead, who.lead, who.lead, who.lead, None)
        if who is None or not await self._within(ctx, who.lead.id):
            return False

        async def begin(task_id: UUID, work: UnitOfWork) -> None:
            now = self.clock.now()
            await weeklies.store.save(
                ctx, replace(issue, task_id=task_id, started_at=now), now, work=work
            )

        ids = [bot.id for bot in who.all]
        return await self._start(
            ctx, scope, "weekly", [key], who.lead, "写这周的周报",
            weekly_text(issue, who, said.zone or zone), await self._room(ctx, scope, group),
            team=ids if len(ids) > 1 else [], begin=begin,
        )  # fmt: skip

    async def _room(self, ctx: TenantContext, scope: str, bots: list[Bot]) -> Conversation:
        """A chat of the project where all of them are, or a new one: they hand work over there."""
        wanted = {bot.id for bot in bots}
        for row in await self.conversations.list_conversations(
            ctx, limit=200, scope_patterns=(scope,)
        ):
            if row.scope_id == scope and row.archived_at is None and wanted <= set(row.bot_ids):
                return row
        draft = ConversationDraft(
            self.ids(), "project", scope, "周报", tuple(bot.id for bot in bots)
        )
        return await self.conversations.create(ctx, draft, self.clock.now())

    async def _within(self, ctx: TenantContext, bot_id: UUID) -> bool:
        now = self.clock.now()
        day = await self.store.recent(ctx, since=now - timedelta(hours=24))
        sent = {row.task_id for row in day if row.task_id is not None}
        return len(sent) < (await self.limits.get(ctx)).wakes and await self.allowed(
            ctx, bot_id, now
        )

    async def look(self, ctx: TenantContext, scope: str, looks: list[Look]) -> int:
        """Wake whoever submitted these trainings, else the project's analyst. One bot looks at
        several at once. Without any bot they stay unnoted, so a later one still hears of them."""
        said = await self.store.get(ctx)
        analyst = (await self.team(ctx, said, scope)).analyst if looks else None
        since = self.clock.now() - timedelta(days=30)
        known = {
            row.key
            for row in (await self.store.recent(ctx, kind="look", since=since) if looks else [])
            if row.scope_id == scope
        }
        groups: dict[UUID, tuple[Bot, Conversation | None, list[Look]]] = {}
        for row in looks:
            if row.key in known:
                continue
            origin = await self._origin(ctx, scope, row.submitted_by)
            bot, chat = origin if origin is not None else (analyst, None)
            if bot is not None:
                groups.setdefault(chat.id if chat else bot.id, (bot, chat, []))[2].append(row)
        started = 0
        for bot, chat, rows in groups.values():
            # The same training may be due for two reasons.
            told = {(r.run_id, r.why): r for r in rows}
            refs = list(dict.fromkeys(r.ref for r in rows))
            ref = refs[0] if len(refs) == 1 else f"{len(refs)} 个训练"
            started += await self._start(
                ctx, scope, "look", [r.key for r in rows], bot, f"看一眼训练 {ref}",
                look_text(list(told.values()), high=said.high), chat,
            )  # fmt: skip
        return started

    async def plan(self, ctx: TenantContext, scope: str, items: list[Unplanned]) -> int:
        """Have the project's analyst, or else whoever submitted them, decide how waiting runs use
        the machines. One bot plans all of them: they compete for the same cards. Told once."""
        if not items:
            return 0
        since = self.clock.now() - timedelta(days=30)
        known = {
            row.key
            for row in await self.store.recent(ctx, kind="look", since=since)
            if row.scope_id == scope
        }
        fresh = [row for row in items if f"plan:{row.item_id}" not in known]
        if not fresh:
            return 0
        bot = (await self.team(ctx, await self.store.get(ctx), scope)).analyst
        chat = None
        if bot is None:
            origins = [await self._origin(ctx, scope, row.submitted_by) for row in fresh]
            bot, chat = next((o for o in origins if o is not None), (None, None))
        if bot is None:
            return 0
        keys = [f"plan:{row.item_id}" for row in fresh]
        title, text = f"规划 {len(fresh)} 个排队实验的资源", plan_text(len(fresh))
        return await self._start(ctx, scope, "look", keys, bot, title, text, chat)

    async def fill(
        self, ctx: TenantContext, scope: str, idle: list[tuple[UUID, str]], waiting: int
    ) -> int:
        """Have the analyst do something about cards nobody uses, by device id and name. Told
        again only after some hours, or when runs have come to wait since."""
        if not idle:
            return 0
        kind = "wait" if waiting else "none"
        told = {
            row.key.rsplit(":", 1)[0]
            for row in await self.store.recent(
                ctx, kind="look", since=self.clock.now() - IDLE_AGAIN
            )
            if row.scope_id == scope
        }
        fresh = [(d, name) for d, name in idle if f"idle:{d}:{kind}" not in told]
        bot = (await self.team(ctx, await self.store.get(ctx), scope)).analyst if fresh else None
        if bot is None:
            return 0
        stamp = f"{self.clock.now():%y%m%d%H%M}"
        keys = [f"idle:{d}:{kind}:{stamp}" for d, _ in fresh]
        text = idle_text([name for _, name in fresh], waiting)
        return await self._start(ctx, scope, "look", keys, bot, "有显卡空着", text)

    async def _origin(
        self, ctx: TenantContext, scope: str, said: JsonObject
    ) -> tuple[Bot, Conversation] | None:
        try:
            chat_id, bot_id = UUID(str(said["conversation_id"])), UUID(str(said["bot_id"]))
        except (KeyError, ValueError):
            return None
        chat, bot = await self.conversations.get(ctx, chat_id), await self.bots.get(ctx, bot_id)
        if (
            chat is None
            or bot is None
            or chat.archived_at is not None
            or chat.scope_id != scope
            or bot.id not in chat.bot_ids
            or bot.status != "active"
        ):
            return None
        return bot, chat

    async def _analyse(self, ctx: TenantContext, since: datetime, scope: str, bot: Bot) -> bool:
        now = self.clock.now()
        runs = await self.store.unattended(ctx, scope, max(since, now - CATCH_UP), now - SETTLES)
        if not runs:
            return False
        ref = runs[0].ref if len(runs) == 1 else f"{len(runs)} 个实验"
        return await self._start(
            ctx,
            scope,
            "analysis",
            [str(run.id) for run in runs],
            bot,
            f"分析实验结果 {ref}",
            analysis_text(runs),
        )

    async def _review(
        self, ctx: TenantContext, said: Automation, scope: str, zone: str, bot: Bot
    ) -> bool:
        now = self.clock.now()
        about, start, end = night(now, said.zone or zone, said.review_at)
        assert said.since is not None
        key = about.isoformat()
        if end <= said.since or now - end > LATE:
            return False
        done = await self.store.recent(ctx, kind="review", since=end - timedelta(days=1))
        if any(row.scope_id == scope and row.key == key for row in done):
            return False
        runs = await self.store.ended(ctx, scope, start, end)
        changes = await self.store.changes(ctx, scope, start, end, bot.id)
        if not runs and not changes:
            await self.store.claim(ctx, scope, "review", [key], "empty", None, now)
            return False
        names = {b.id: b.name for b in await self.bots.list_bots(ctx)}
        text = review_text(about, runs, changes, names)
        return await self._start(ctx, scope, "review", [key], bot, f"每日复核 {key}", text)

    async def _chat(self, ctx: TenantContext, scope: str, bot: Bot) -> Conversation:
        """The chat of this project where the bot was last at work, or a new one."""
        rows = await self.conversations.list_conversations(ctx, limit=200, scope_patterns=(scope,))
        for row in rows:
            if row.scope_id == scope and bot.id in row.bot_ids:
                return row
        draft = ConversationDraft(self.ids(), "project", scope, f"{bot.name} · 实验", (bot.id,))
        return await self.conversations.create(ctx, draft, self.clock.now())

    async def _start(
        self,
        ctx: TenantContext,
        scope: str,
        kind: WorkKind,
        keys: list[str],
        bot: Bot,
        title: str,
        text: str,
        chat: Conversation | None = None,
        *,
        team: Sequence[UUID] = (),
        begin: Callable[[UUID, UnitOfWork], Awaitable[None]] | None = None,
    ) -> bool:
        now = self.clock.now()
        if not await self._within(ctx, bot.id):
            await self._claim(ctx, scope, kind, keys, "limited", None, now)
            return False
        chat = chat or await self._chat(ctx, scope, bot)
        key, message_id = self.ids(), self.ids()
        created_by: JsonObject = {
            "kind": "user",
            "id": str(ctx.user_id),
            "message_id": str(message_id),
            "source": AUTOMATION_SOURCE,
            "trust": "internal",
            **({TEAM: [str(key) for key in team]} if team else {}),
        }
        async with self.transaction(ctx) as work:
            fresh = await self._claim(ctx, scope, kind, keys, "sent", key, now, work=work)
            if not fresh:
                return False
            await self.tasks.create(
                ctx,
                TaskDraft(
                    key,
                    bot.id,
                    title[:200],
                    created_by,
                    text[:20000],
                    scope_id=scope,
                    conversation_id=chat.id,
                ),
                now,
                work=work,
            )
            await self.conversations.post(
                ctx,
                MessageDraft(
                    message_id,
                    chat.id,
                    "user",
                    ctx.user_id,
                    "user",
                    [{"type": "text", "text": text[:4000]}],
                    text[:4000],
                    trust="internal",
                ),
                now,
                work=work,
            )
            await self.conversations.assign_task(ctx, message_id, key, work=work)
            if begin is not None:
                await begin(key, work)
        return True

    async def _claim(
        self,
        ctx: TenantContext,
        scope: str,
        kind: WorkKind,
        keys: list[str],
        outcome: WorkOutcome,
        task_id: UUID | None,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> list[str]:
        return await self.store.claim(ctx, scope, kind, keys, outcome, task_id, now, work=work)
