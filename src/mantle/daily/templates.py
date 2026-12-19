"""Built-in collection templates (m34 §4.2.1; 0010 DS-3-2). Readers default to nobody."""

from dataclasses import dataclass

from mantle.substrate.collections_protocol import Field, FieldType


@dataclass(frozen=True, slots=True)
class Template:
    key: str
    name: str
    icon: str
    description: str
    fields: tuple[Field, ...]
    docs: tuple[str, ...] = ()
    """Document templates this collection is good for (「可生成：…」)."""


def _f(
    key: str,
    label: str,
    kind: FieldType = "text",
    *,
    choices: tuple[str, ...] = (),
    currency: str = "",
    private: bool = False,
    expiry: bool = False,
    required: bool = False,
) -> Field:
    options: dict[str, object] = {}
    if choices:
        options["choices"] = list(choices)
    if currency:
        options["currency"] = currency
    return Field(key, label, kind, options, private, expiry, required)  # type: ignore[arg-type]


TEMPLATES: tuple[Template, ...] = (
    Template(
        "profile",
        "个人档案",
        "user",
        "经历、获奖、项目、技能，写简历和申请材料用",
        (
            _f("when", "时间"),
            _f("title", "名称", required=True),
            _f(
                "category",
                "类别",
                "select",
                choices=("获奖", "经历", "项目", "论文", "技能", "教育"),
            ),
            _f("proof", "证明"),
            _f("note", "备注", "longtext"),
        ),
        ("简历", "奖学金申请 · 个人事迹", "个人陈述", "获奖清单"),
    ),
    Template(
        "contacts",
        "联系人",
        "users",
        "人和关系、生日、上次联系",
        (
            _f("name", "姓名", required=True),
            _f("relation", "关系"),
            _f("birthday", "生日", "date", expiry=True),
            _f("last_contact", "上次联系"),
            _f("phone", "电话", private=True),
            _f("note", "备注", "longtext"),
        ),
        ("节日问候清单",),
    ),
    Template(
        "accounts",
        "账号与会员",
        "key",
        "服务、到期、续费方式（不存密码）",
        (
            _f("service", "服务", required=True),
            _f("expires", "到期", "date", expiry=True),
            _f("fee", "费用", "money", currency="CNY"),
            _f("renewal", "续费", "select", choices=("自动续费", "手动")),
            _f("note", "备注"),
        ),
        ("本月订阅支出",),
    ),
    Template(
        "ids",
        "证件",
        "shield",
        "证件到期；号码为私密字段，不发给模型",
        (
            _f("kind", "证件", required=True),
            _f("number", "号码", private=True),
            _f("expires", "到期", "date", expiry=True),
        ),
    ),
    Template(
        "things",
        "物品与保修",
        "briefcase",
        "买了什么、保修到哪天、凭证在哪",
        (
            _f("item", "物品", required=True),
            _f("bought", "购买", "date"),
            _f("price", "价格", "money", currency="CNY"),
            _f("warranty", "保修到期", "date", expiry=True),
            _f("receipt", "凭证"),
        ),
        ("保修清单",),
    ),
    Template(
        "reading",
        "读书与观影",
        "book",
        "读了什么、想读什么、一句话感受",
        (
            _f("title", "名称", required=True),
            _f("kind", "类型", "select", choices=("书", "视频", "文章", "播客")),
            _f("status", "状态", "select", choices=("想读", "在读", "读完", "放弃")),
            _f("feeling", "感受", "longtext"),
        ),
        ("年度书单",),
    ),
    Template(
        "journal",
        "日记 / 情绪",
        "heart",
        "每天一两句：发生了什么、心情怎样",
        (
            _f("day", "日期", "date", required=True),
            _f("mood", "心情", "select", choices=("很好", "不错", "一般", "低落", "很差")),
            _f("note", "记录", "longtext"),
        ),
    ),
    Template(
        "health",
        "健康记录",
        "heart",
        "体重、睡眠、运动、体检、用药",
        (
            _f("day", "日期", "date", required=True),
            _f("item", "项目", "select", choices=("体重", "睡眠", "运动", "体检", "用药", "其他")),
            _f("value", "数值"),
            _f("note", "备注"),
        ),
    ),
    Template(
        "ledger",
        "记账",
        "chart",
        "每一笔花了多少、花在哪",
        (
            _f("day", "日期", "date", required=True),
            _f("amount", "金额", "money", currency="CNY", required=True),
            _f(
                "category",
                "分类",
                "select",
                choices=("餐饮", "交通", "购物", "住房", "学习", "娱乐", "医疗", "其他"),
            ),
            _f("note", "备注"),
        ),
        ("本月支出",),
    ),
    Template(
        "applications",
        "投递与面试",
        "briefcase",
        "公司、岗位、投递日期、进度和下一步",
        (
            _f("company", "公司", required=True),
            _f("role", "岗位"),
            _f("applied", "投递日期", "date"),
            _f(
                "status",
                "状态",
                "select",
                choices=("准备中", "已投递", "笔试", "面试", "offer", "未通过"),
            ),
            _f("next", "下一步时间", "datetime", expiry=True),
            _f("note", "备注", "longtext"),
        ),
        ("投递进度表",),
    ),
    Template(
        "courses",
        "课程与成绩",
        "cap",
        "课程、学分、成绩、考试时间",
        (
            _f("course", "课程", required=True),
            _f("term", "学期"),
            _f("credit", "学分", "number"),
            _f("score", "成绩", "number"),
            _f("exam", "考试日期", "date", expiry=True),
        ),
        ("成绩单",),
    ),
    Template(
        "travel",
        "旅行",
        "globe",
        "去哪、什么时候、订单在哪",
        (
            _f("trip", "行程", required=True),
            _f("start", "出发", "date"),
            _f("end", "返回", "date"),
            _f("place", "目的地"),
            _f("booking", "订单号", private=True),
            _f("note", "备注", "longtext"),
        ),
    ),
)
BY_KEY = {t.key: t for t in TEMPLATES}
ICONS = frozenset(
    {
        "user",
        "users",
        "key",
        "shield",
        "briefcase",
        "book",
        "heart",
        "chart",
        "cap",
        "globe",
        "table",
    }
)
