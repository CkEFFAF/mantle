"""The brief a bot gets for a document: confirmed rows, no private fields, numbered sources."""

from uuid import UUID

from mantle.daily.docs import BRIEF_LIMIT, DOC_TEMPLATES, build_brief
from mantle.daily.templates import BY_KEY
from mantle.substrate.collections_protocol import Collection, Row

PROFILE = BY_KEY["profile"]
CONTACTS = BY_KEY["contacts"]


def collection(template_key: str, n: int) -> Collection:
    t = BY_KEY[template_key]
    return Collection(UUID(int=n), t.key, t.name, t.icon, t.description, t.key, fields=t.fields)


def test_brief_numbers_rows_and_leaves_out_private_and_unconfirmed() -> None:
    profile, contacts = collection("profile", 1), collection("contacts", 2)
    rows = [
        Row(
            UUID(int=11),
            profile.id,
            {"when": "2026.11", "title": "校级一等奖学金", "category": "获奖"},
        ),
        Row(UUID(int=12), profile.id, {"title": "还没确认的经历"}, confirmed=False),
    ]
    people = [
        Row(
            UUID(int=21),
            contacts.id,
            {"name": "王老师", "relation": "导师", "phone": "13800000000"},
            secret_keys=("phone",),
        )
    ]
    brief = build_brief("简历", "突出科研经历", [(profile, rows), (contacts, people)])
    assert brief.title == "生成文档：简历" and brief.used_rows == 2 and not brief.truncated
    assert "[1] 个人档案 · 时间: 2026.11; 名称: 校级一等奖学金; 类别: 获奖" in brief.description
    assert "[2] 联系人 · 姓名: 王老师; 关系: 导师" in brief.description
    assert "还没确认" not in brief.description
    # Even a private value that slipped into ``values`` is not written: fields decide.
    assert "13800000000" not in brief.description
    assert "突出科研经历" in brief.description and DOC_TEMPLATES["简历"] in brief.description
    assert "来源" in brief.description


def test_brief_stops_before_the_task_limit() -> None:
    profile = collection("profile", 3)
    rows = [Row(UUID(int=100 + i), profile.id, {"title": "长" * 400}) for i in range(80)]
    brief = build_brief("获奖清单", "", [(profile, rows)])
    assert brief.truncated and 0 < brief.used_rows < 80
    assert len(brief.description) < 20_000 and BRIEF_LIMIT < 20_000


def test_unknown_templates_still_get_a_frame() -> None:
    brief = build_brief(
        "学院推荐表",
        "",
        [(collection("profile", 4), [Row(UUID(int=5), UUID(int=4), {"title": "x"})])],
    )
    assert "学院推荐表" in brief.description and brief.used_rows == 1
