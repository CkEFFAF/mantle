"""The visual authoring guide is shipped verbatim and scoped to author duties."""

import json
import re
import tomllib
from pathlib import Path

from mantle.gateway.skills import BUILTINS, duty_guidance
from mantle.learning.duties import DUTIES
from mantle.learning.skills import DRAWING, SKILL, VISUAL
from mantle.learning.visual_checker import check_frames
from mantle.learning.visuals import COMPONENTS, check_visual
from mantle.substrate.skills_protocol import check_skill

ROOT = Path(__file__).resolve().parents[2]
GUIDE = "packages/mantle-visuals/skill/SKILL.md"
DRAW = "packages/mantle-visuals/skill/BOT.md"


def test_visual_skill_matches_the_versioned_wheel_resource() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    wheel = project["tool"]["hatch"]["build"]["targets"]["wheel"]
    assert wheel["force-include"][GUIDE] == "mantle/learning/visual_skill.md"
    check_skill(VISUAL)
    assert BUILTINS["mantle-learning-visual"] == VISUAL
    assert VISUAL.body == (ROOT / GUIDE).read_text(encoding="utf-8")
    assert VISUAL.source == "builtin" and VISUAL.id is None and VISUAL.files == ()


def test_only_the_illustrator_gets_the_drawing_guide() -> None:
    assert "learning.visual" in DUTIES
    for duty in DUTIES:
        assert duty_guidance(duty) == ((DRAWING,) if duty == "learning.visual" else (SKILL,))
    assert DRAWING not in duty_guidance("research.diagnose")
    assert not duty_guidance("unregistered")


def test_the_drawing_guide_asks_for_nothing_the_task_does_not_have() -> None:
    """Whoever draws in a task hands in data. The commands of the toolkit are not there."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    wheel = project["tool"]["hatch"]["build"]["targets"]["wheel"]
    assert wheel["force-include"][DRAW] == "mantle/learning/visual_bot.md"
    assert DRAWING.body == (ROOT / DRAW).read_text(encoding="utf-8")
    assert DRAW.rpartition("/")[2] in (ROOT / "Dockerfile").read_text(encoding="utf-8")
    check_skill(DRAWING)
    assert "node bin" not in DRAWING.body and "mantle-visuals.js" not in DRAWING.body
    offered = sorted(COMPONENTS - {"image"})
    assert [name for name in offered if f"- {name}：" not in DRAWING.body] == []


async def test_the_examples_in_the_drawing_guide_pass_without_a_remark() -> None:
    examples = re.findall(r"```json\n(.*?)\n```", DRAWING.body, re.S)
    assert len(examples) == 2
    for raw in examples:
        example = json.loads(raw)
        assert await check_frames(*check_visual(example["spec"], example["explanation"])) == ()
