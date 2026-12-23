"""Daily routines (m34 §2.4, §4.4.2; 0010 §6): a schedule, a dedicated bot and its standing
instructions. A routine is stored as an M5 schedule trigger whose task answers in the daily
group chat; this module only holds the built-in templates and turns one sentence into a draft.
"""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_protocol import BotStore
from mantle.substrate.triggers_protocol import (
    Trigger,
    TriggerConflict,
    TriggerMissing,
    TriggerStore,
)
from mantle.substrate.workspaces_protocol import Workspace, WorkspaceStore, bot_workspace_domains

type Supervision = Literal["auto", "confirm", "step"]
type RoutineAction = Literal["schedule", "collect", "generate", "confirm", "send"]


async def preview_schedule(
    ctx: TenantContext,
    routine_id: UUID,
    version: int,
    *,
    triggers: TriggerStore,
    bots: BotStore,
    spaces: WorkspaceStore,
    current_group: Callable[[Workspace], Awaitable[UUID | None]],
    clock: Clock,
) -> tuple[Trigger, UUID, bool]:
    """Resolve the same roster and group as the daily surface. Never provision a room."""
    item = await triggers.get(ctx, routine_id)
    if item is None or item.kind != "schedule":
        raise TriggerMissing
    space = next((s for s in await spaces.list_workspaces(ctx) if s.key == "daily"), None)
    if space is None or space.hidden or not any(b.bot_id == item.bot_id for b in space.bots):
        raise TriggerMissing
    bot = await bots.get(ctx, item.bot_id)
    if bot is None or "daily" not in await bot_workspace_domains(spaces, ctx, bot):
        raise TriggerMissing
    group = await current_group(space)
    if group is None or item.task_template.get("conversation_id") != str(group):
        raise TriggerMissing
    if item.version != version:
        raise TriggerConflict
    allowed = bot.status == "active" and await spaces.automation_allowed(ctx, bot.id, clock.now())
    return item, group, allowed


@dataclass(frozen=True, slots=True)
class PreviewStep:
    action: RoutineAction
    expected_input: str
    expected_output: str
    stop_before: bool = False


def preview_steps(mode: Supervision) -> tuple[PreviewStep, ...]:
    """Explain the existing single-delivery M5 routine without running a task.

    No device step is available. Confirmation modes here describe hypothetical
    checkpoints only. They never grant authority or alter the stored trigger.
    """
    steps = [
        PreviewStep("schedule", "已保存的时间和时区", "触发例程"),
        PreviewStep("collect", "Bot 有权读取的日常资料", "整理所需的上下文"),
        PreviewStep("generate", "例程要求与上下文", "群聊消息草稿"),
    ]
    if mode in ("step", "confirm"):
        steps.append(PreviewStep("confirm", "群聊消息草稿", "等待本人确认", True))
    steps.append(PreviewStep("send", "群聊消息草稿", "发送到当前日常群聊", mode == "auto"))
    return tuple(steps)


FOOTER = (
    "\n\n（这是一个定时例程。用 daily.calendar.list、daily.todos.list 和 daily.collection.query"
    " 读取数据，只写有依据的内容；需要我确认的事用 daily.capture 放进收件箱，不要直接替我做决定。"
    "简短，适合手机上看。）"
)


@dataclass(frozen=True, slots=True)
class RoutineTemplate:
    key: str
    name: str
    bot_slug: str
    cron: str
    when: str
    """The schedule in words, as the card shows it (「每天 08:00」)."""
    instructions: str


TEMPLATES: tuple[RoutineTemplate, ...] = (
    RoutineTemplate(
        "morning_brief",
        "每日早报",
        "scheduler",
        "0 8 * * *",
        "每天 08:00",
        "给我今天的早报：今天的日程（时间 + 事项）、今天到期和已逾期的待办、收件箱里等我确认的条数。"
        "最多 6 行；没有安排就说「今天没有安排」。",
    ),
    RoutineTemplate(
        "daily_report",
        "每日汇报",
        "scheduler",
        "0 21 * * *",
        "每天 21:00",
        "写今天的汇报：完成了哪些待办、开过哪些会、目标有什么进展，以及明天第一件要做的事。"
        "今天什么都没有就只回一句「今天没有可汇报的」。",
    ),
    RoutineTemplate(
        "weekly_review",
        "每周回顾",
        "scheduler",
        "0 18 * * 5",
        "每周五 18:00",
        "做本周回顾：本周完成的待办和日程、各个目标的进展、拖着没做的事，最后给下周最重要的三件事。",
    ),
    RoutineTemplate(
        "expiry_watch",
        "到期提醒",
        "life-assistant",
        "0 9 * * *",
        "每天 09:00",
        "检查我共享给你的集合里带到期日的条目（证件、会员、保修、生日等），列出 30 天、7 天、1 天内"
        "到期的；没有就不用回复内容，只回「没有快到期的」。",
    ),
    RoutineTemplate(
        "inbox_sweep",
        "收件箱整理",
        "archivist",
        "30 20 * * *",
        "每天 20:30",
        "看看收件箱里还有多少条等我确认，按类型分组列出最重要的 5 条，提醒我处理。",
    ),
)
BY_KEY = {t.key: t for t in TEMPLATES}

_BOT_WORDS: tuple[tuple[str, str], ...] = (
    ("台账|报销|网页|填表|提交", "clerk"),
    ("资讯|热点|新闻|订阅|论文速递", "news-scout"),
    ("购物|买|家务|生活|快递|保修|到期|会员", "life-assistant"),
    ("档案|整理|收件箱|集合|记录", "archivist"),
)
_WEEK = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 0, "天": 0}
_NUM = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}


@dataclass(frozen=True, slots=True)
class RoutineDraft:
    name: str
    bot_slug: str
    cron: str
    when: str
    instructions: str


class UnclearSchedule(ValueError):
    """The sentence names no schedule we can turn into a cron rule."""


def _number(text: str) -> int:
    if text.isdigit():
        return int(text)
    if len(text) == 1:
        return _NUM[text]
    if text.startswith("十"):
        return 10 + _NUM[text[1]]
    if text.endswith("十"):
        return _NUM[text[0]] * 10
    return _NUM[text[0]] * 10 + _NUM[text[2]]


_N = r"([0-9]{1,2}|[零一二两三四五六七八九十]{1,3})"


def _time(text: str) -> tuple[int, int] | None:
    found = re.search(
        r"(早上|上午|中午|下午|傍晚|晚上|凌晨)?\s*"
        + _N
        + r"\s*(?:[点:：时])\s*(半|一刻|"
        + _N
        + r"\s*分?)?",
        text,
    )
    if found is None:
        return None
    period, hour_text, minute_text = found.group(1), found.group(2), found.group(3)
    hour = _number(hour_text)
    minute = 0
    if minute_text == "半":
        minute = 30
    elif minute_text == "一刻":
        minute = 15
    elif minute_text:
        minute = _number(found.group(4))
    if period in ("下午", "傍晚", "晚上") and hour < 12:
        hour += 12
    if period == "中午" and hour < 6:
        hour += 12
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


def parse(text: str) -> RoutineDraft:
    """「每周五下午 4 点半把本周工作填进台账」→ cron ``30 16 * * 5``, bot ``clerk``."""
    sentence = text.strip()
    if not 2 <= len(sentence) <= 300:
        raise UnclearSchedule
    at = _time(sentence)
    hour, minute = at if at else (9, 0)
    when_time = f"{hour:02d}:{minute:02d}"
    if found := re.search(r"(?:每周|每星期|每个?礼拜)([一二三四五六日天])", sentence):
        day = _WEEK[found.group(1)]
        cron, when = f"{minute} {hour} * * {day}", f"每周{found.group(1)} {when_time}"
    elif found := re.search(r"每月\s*" + _N + r"\s*[号日]", sentence):
        day = _number(found.group(1))
        if not 1 <= day <= 28:
            raise UnclearSchedule
        cron, when = f"{minute} {hour} {day} * *", f"每月 {day} 号 {when_time}"
    elif "工作日" in sentence:
        cron, when = f"{minute} {hour} * * 1-5", f"工作日 {when_time}"
    elif "周末" in sentence:
        cron, when = f"{minute} {hour} * * 0,6", f"周末 {when_time}"
    elif re.search(r"每天|每日|每晚|每早|天天", sentence) or at is not None:
        cron, when = f"{minute} {hour} * * *", f"每天 {when_time}"
    else:
        raise UnclearSchedule
    bot = next((slug for words, slug in _BOT_WORDS if re.search(words, sentence)), "scheduler")
    task = re.sub(
        r"^(每周|每星期|每个?礼拜)[一二三四五六日天]|^每月\s*\S{1,3}[号日]|^(每天|每日|每晚|每早|天天|工作日|周末)",
        "",
        sentence,
    )
    task = re.sub(
        r"^\s*(早上|上午|中午|下午|傍晚|晚上|凌晨)?\s*"
        + _N
        + r"\s*[点:：时]\s*(半|一刻|"
        + _N
        + r"\s*分?)?",
        "",
        task,
    )
    task = task.strip(" ，,。：:") or sentence
    name = task[:20]
    return RoutineDraft(name, bot, cron, when, task)
