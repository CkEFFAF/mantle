"""Documents from collection data (m34 §4.2.4; 0010 DS-3-7): the brief a dedicated bot gets.

The brief carries only confirmed rows and non-private fields (the caller reads them with
``rows_for_bots``), numbers every row so each sentence can cite it, and asks for a source list at
the end. Generation itself is an ordinary bot task in the daily group chat (0007 §3).
"""

from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import JsonValue

from mantle.substrate.collections_protocol import Collection, Row

BRIEF_LIMIT = 19_000
"""Task descriptions hold at most 20 000 characters; leave room for the frame."""

DOC_TEMPLATES: dict[str, str] = {
    "简历": "一页中文简历：基本方向一句话；教育；研究 / 项目经历（倒序，每条 1–2 句成果）；获奖；技能。",
    "奖学金申请 · 个人事迹": "800–1200 字个人事迹：学习成绩、科研成果、获奖、社会工作、个人品质，按重要性排序，第一人称。",
    "个人陈述": "约 800 字个人陈述：研究兴趣的由来、做过的事和收获、为什么申请、未来计划。",
    "获奖清单": "按时间倒序的表格：时间、奖项、级别、证明材料。",
    "本月订阅支出": "本月订阅与会员支出表：服务、费用、到期、续费方式，最后给合计和可以取消的建议。",
    "保修清单": "物品保修表：物品、购买日期、保修到期，按到期先后排序，标出 90 天内到期的。",
    "节日问候清单": "需要问候的人：姓名、关系、上次联系，并为每人写一句合适的问候。",
    "年度书单": "年度书单：读完的、在读的、想读的分组，每本一句感受。",
    "投递进度表": "投递进度：公司、岗位、状态、下一步时间，按下一步时间排序，列出本周要做的事。",
    "成绩单": "课程成绩表：课程、学期、学分、成绩，并计算加权平均分。",
    "本月支出": "本月支出汇总：按分类合计、前五大支出、与上月比较（如有数据）。",
}


@dataclass(frozen=True, slots=True)
class Brief:
    title: str
    description: str
    used_rows: int
    truncated: bool


def _cell(value: JsonValue) -> str:
    if isinstance(value, dict) and "amount" in value:
        return f"{value['amount']} {value.get('currency', '')}".strip()
    if isinstance(value, list):
        return "、".join(str(v) for v in value)
    if isinstance(value, bool):
        return "是" if value else "否"
    return str(value)


def row_line(n: int, collection: Collection, row: Row) -> str:
    parts = [
        f"{f.label}: {_cell(row.values[f.key])}"
        for f in collection.fields
        if not f.private and f.key in row.values
    ]
    return f"[{n}] {collection.name} · " + "; ".join(parts)


def build_brief(
    template: str, instructions: str, data: Sequence[tuple[Collection, Sequence[Row]]]
) -> Brief:
    outline = DOC_TEMPLATES.get(template, "按标题的常见格式写。")
    lines: list[str] = []
    size, truncated, n = 0, False, 0
    for collection, rows in data:
        for row in rows:
            if not row.confirmed:
                continue  # Unconfirmed rows never reach a model (m34 §4.2.4).
            line = row_line(n + 1, collection, row)
            if size + len(line) + 1 > BRIEF_LIMIT:
                truncated = True
                break
            n += 1
            lines.append(line)
            size += len(line) + 1
    request = instructions.strip()
    description = "\n".join(
        [
            f"请根据下面的数据写一份「{template}」。",
            f"格式要求：{outline}",
            *([f"我的额外要求：{request}"] if request else []),
            "规则：只用下面给出的数据，不要编造经历、数字或日期；每句有依据的话在句末用 [编号] 标出"
            "来源；没有数据支撑的栏目写「（待补充）」；文末附「来源」清单（编号 + 集合名 + 条目）。"
            "私密字段（证件号、电话等）没有提供给你，也不要索要；需要时写「（本人填写）」。",
            "",
            "数据：",
            *lines,
            *(["（数据太多，后面的条目没有放进来。）"] if truncated else []),
        ]
    )
    return Brief(f"生成文档：{template}"[:200], description, n, truncated)
