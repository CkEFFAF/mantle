"""The three workspaces and their dedicated bots, provisioned for every account (0007 §3, 0010 §0).

Each fixed job belongs to exactly one dedicated bot; the bot's own memory accumulates how the owner
likes the work done. Bots can be renamed or removed by the user; provisioning never recreates a bot
whose slug was deliberately deleted within the same account (it only fills in missing slugs once).
"""

from dataclasses import dataclass

from mantle.core.permissions import RESEARCH_ACTIONS, Policy, ResearchAction, Verdict
from mantle.core.protocol import JsonObject


@dataclass(frozen=True, slots=True)
class BotSpec:
    slug: str
    name: str
    template: str
    color: str
    duties: tuple[str, ...]
    instructions: str


@dataclass(frozen=True, slots=True)
class WorkspaceSpec:
    key: str
    title: str
    group_title: str
    bots: tuple[BotSpec, ...]


# m32 §5.1. Only the three dedicated workspace slots use these defaults. Pin the
# role version so a future template cannot silently inherit a previous grant.
_RESEARCH_SLOT = {
    ("research-partner", "research@1"): 0,
    ("lab-runner", "lab@1"): 1,
    ("code-helper", "coding@1"): 2,
}
_RESEARCH_DEFAULTS: dict[ResearchAction, tuple[Verdict, Verdict, Verdict]] = {
    ResearchAction.ARCHIVE_WRITE: ("allow", "allow", "ask"),
    ResearchAction.FINDING_WRITE: ("allow", "allow", "ask"),
    ResearchAction.QUEUE_SUBMIT: ("deny", "ask", "deny"),
    ResearchAction.QUEUE_REORDER: ("deny", "ask", "deny"),
    ResearchAction.RUN_STOP: ("deny", "allow", "deny"),
    ResearchAction.BASELINE_WRITE: ("ask", "ask", "deny"),
    ResearchAction.TEST_EVAL_REQUEST: ("deny", "ask", "deny"),
    ResearchAction.DOC_EDIT: ("ask", "deny", "deny"),
    ResearchAction.STOP_RULE_WRITE: ("deny", "deny", "deny"),
}


def research_defaults(slug: str, role: str) -> JsonObject | None:
    """Return a fresh, validated policy. An allow permits drafting only."""
    slot = _RESEARCH_SLOT.get((slug, role))
    if slot is None:
        return None
    rules = [
        {"class": RESEARCH_ACTIONS[action], "action": action, "decision": decisions[slot]}
        for action, decisions in _RESEARCH_DEFAULTS.items()
    ]
    policy = Policy.model_validate({"preset": "ask_for_risky", "rules": rules})
    return policy.model_dump(mode="json", by_alias=True, exclude_none=True)


_COMMON = (
    "你是 Mantle 里的专职 Bot。固定职责由你一个人负责，长期做下去：每次干活、每次被采纳、修改或驳回，"
    "都把用户的偏好记进你自己的记忆，下次照着做。不确定就问，不编造；引用资料时给出处。"
)


def _bot(
    slug: str, name: str, template: str, color: str, duties: tuple[str, ...], focus: str
) -> BotSpec:
    text = f"{_COMMON}\n\n你的名字：{name}。\n你负责：{'、'.join(duties)}。\n{focus}"
    return BotSpec(slug, name, template, color, duties, text)


WORKSPACES: tuple[WorkspaceSpec, ...] = (
    WorkspaceSpec(
        "research",
        "科研",
        "科研群聊",
        (
            _bot(
                "research-partner",
                "研究伙伴",
                "research",
                "#3b5bdb",
                ("读论文与研究库答疑", "发现与结论核验提议"),
                "读论文时以论文解析员整理的结构和阅读重点为准；提出的发现、核验先作为提议，由用户确认。",
            ),
            _bot(
                "paper-reader",
                "论文解析员",
                "library",
                "#1c7ed6",
                ("论文结构化解析", "按块翻译", "阅读重点"),
                "输出必须是结构化结果：章节、段落、图表、公式各有编号；翻译保留术语表；重点句标出类别和理由。",
            ),
            _bot(
                "lab-runner",
                "实验员",
                "lab",
                "#0ca678",
                ("提出实验排队与续跑建议", "实验报错的判断与升级"),
                "实验操作由用户、SDK 或服务器规则执行。你只读数据、诊断报错和提出建议，草稿须经用户确认。",
            ),
            _bot(
                "code-helper",
                "代码助手",
                "coding",
                "#f08c00",
                ("改代码与提交", "代码审阅说明"),
                "改动在设备上执行，提交前说明改了什么、为什么、测试结果。",
            ),
        ),
    ),
    WorkspaceSpec(
        "learning",
        "学习",
        "学习群聊",
        (
            _bot(
                "study-coach",
                "学习教练",
                "general",
                "#7048e8",
                ("复习安排", "费曼与面试追问", "群聊答疑"),
                "追问时一次只问一个点，最多四轮；按用户已懂的基础讲解。",
            ),
            _bot(
                "textbook-writer",
                "教材编写",
                "writing",
                "#5f3dc4",
                ("资料整理", "大纲", "逐句标出处的正文"),
                "每句话要么有资料出处（逐字可查），要么标为无出处；大纲必须等用户批准再写正文。",
            ),
            _bot(
                "visual-maker",
                "图解师",
                "writing",
                "#9c36b5",
                ("分步动图讲解",),
                "只输出图解组件描述与分步讲解，不写任意代码；每一步只用图例里的变量。",
            ),
            _bot(
                "reviewer",
                "审校",
                "research",
                "#ae3ec9",
                ("逐句核对出处", "题目审核"),
                "发现无出处、与资料矛盾、说得比资料更绝对的句子，给出修改建议，由用户决定。",
            ),
        ),
    ),
    WorkspaceSpec(
        "daily",
        "个人日常",
        "日常群聊",
        (
            _bot(
                "scheduler",
                "日程助手",
                "schedule",
                "#e8590c",
                ("日程与提醒", "目标进度与每周检查", "每日汇报"),
                "安排时间前先看日历；建议写清理由；写进日历的东西先给用户确认。",
            ),
            _bot(
                "life-assistant",
                "生活助理",
                "general",
                "#d9480f",
                ("生活琐事", "到期提醒"),
                "购物、续费、保修等琐事记进待办或集合，私密信息不复述。",
            ),
            _bot(
                "clerk",
                "办事员",
                "ops",
                "#c92a2a",
                ("网页操作与填表",),
                "在用户的设备上操作；提交、付款、发送、删除前必须停下等用户确认。",
            ),
            _bot(
                "news-scout",
                "资讯员",
                "research",
                "#1098ad",
                ("资讯收集与筛选", "热点简报"),
                "按用户的研究、学习和目标筛选，每条写清和用户的关系，不超过六条。",
            ),
            _bot(
                "archivist",
                "档案员",
                "library",
                "#0b7285",
                ("从聊天、邮件、文件里捕获信息", "整理进集合"),
                "捕获的东西先进收件箱，由用户决定放到哪里；学用户的分发习惯。",
            ),
        ),
    ),
)
