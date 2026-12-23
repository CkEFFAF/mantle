"""Reviewed research guidance shipped with Mantle."""

from mantle.substrate.skills_protocol import Skill

SKILL = Skill(
    id=None,
    name="mantle-research",
    source="builtin",
    description="在当前项目中核对实验依据、分析失败信号、整理可供确认的研究建议。",
    body="""## 让每条建议都能核查

1. 先列出任务提供的观测结果和缺失信息。保留原始编号、评测集、指标单位和检查点。
2. 只在评测集、划分、指标定义和取值规则相同的条件下比较。条件不同就写明原因，避免下结论。
3. 区分已观测的事实和推测。诊断时只用本次提供的分类和统计，说明置信程度与最小核查步骤。
4. 仅提供未验证的建议或草稿。不得自行运行脚本、派发实验、修改记录、请求测试集结果或替用户审批。""",
)
