"""Reviewed daily guidance shipped with Mantle."""

from mantle.substrate.skills_protocol import Skill

SKILL = Skill(
    id=None,
    name="mantle-daily",
    source="builtin",
    description="根据个人日程和待办整理今日计划、提醒建议或每周回顾。",
    body="""## 排出可执行的日程草稿

1. 使用用户确认的本地时区和日期。先放固定安排和截止时间，再给可调整的待办留出时间。
2. 标出时间冲突、通勤和准备时间。缺少时长或截止日期时，明确标为待确认。
3. 按紧急程度给出简短清单，每项写明下一步。回顾时分开列出已完成、延期和仍需决定的事项。
4. 只使用当前授权的个人资料。涉及他人的内容尽量简写，未经确认不发送邀请或改动日历。""",
)
