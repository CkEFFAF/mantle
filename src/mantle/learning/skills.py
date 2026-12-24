"""Reviewed learning guidance shipped with Mantle."""

from importlib.resources import files
from pathlib import Path

from mantle.substrate.skills_protocol import Skill

SKILL = Skill(
    id=None,
    name="mantle-learning",
    source="builtin",
    description="把指定学习资料整理成有出处的大纲、讲解、练习或审校草稿。",
    body="""## 从熟悉的概念讲到新知识

1. 先找一个学习者已经确认掌握的概念。没有可靠记录时，从例子入手，别假设对方已经懂了。
2. 每节只解决一个问题。用小例子讲清每一步，说明换一个条件会怎样，再指出最容易混淆的地方。
3. 逐句核对事实和出处。引文要能在给定材料中找到，找不到依据就标明，别补造书名、页码或链接。
4. 出题时只考本节内容，先独立求解，再核对答案。审校时指出原句、原因和最小改动。
5. 按当前任务要求的格式提交草稿，保留原有章节和材料编号，等用户确认。""",
)


def _visual_body(name: str, source: str) -> str:
    """Read the wheel resource or the same source file in a checkout, never from cwd."""
    resource = files("mantle.learning").joinpath(name)
    if resource.is_file():
        return resource.read_text(encoding="utf-8")
    src = Path(__file__).resolve().parents[2]
    if src.name != "src" or not (src.parent / "pyproject.toml").is_file():
        raise FileNotFoundError("Missing built-in visual skill")
    return (src.parent / "packages/mantle-visuals/skill" / source).read_text(encoding="utf-8")


VISUAL = Skill(
    id=None,
    name="mantle-learning-visual",
    source="builtin",
    description="为学习章节或概念制作图解、动图与板书草稿，编排分镜并检查讲解和画面。",
    body=_visual_body("visual_skill.md", "SKILL.md"),
)

DRAWING = Skill(
    id=None,
    name="mantle-learning-drawing",
    source="builtin",
    description="图解任务里能用的组件、字段、步骤写法和两份完整范例。",
    body=_visual_body("visual_bot.md", "BOT.md"),
)
"""For a task that hands in data only. The guide above is for agents that have the toolkit."""
