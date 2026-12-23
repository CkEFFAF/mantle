"""The visual authoring guide is shipped verbatim and scoped to author duties."""

import tomllib
from pathlib import Path

from mantle.gateway.skills import BUILTINS, duty_guidance
from mantle.learning.duties import DUTIES
from mantle.learning.skills import SKILL, VISUAL
from mantle.substrate.skills_protocol import check_skill

ROOT = Path(__file__).resolve().parents[2]
GUIDE = "packages/mantle-visuals/skill/SKILL.md"


def test_visual_skill_matches_the_versioned_wheel_resource() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    wheel = project["tool"]["hatch"]["build"]["targets"]["wheel"]
    assert wheel["force-include"][GUIDE] == "mantle/learning/visual_skill.md"
    check_skill(VISUAL)
    assert BUILTINS["mantle-learning-visual"] == VISUAL
    assert VISUAL.body == (ROOT / GUIDE).read_text(encoding="utf-8")
    assert VISUAL.source == "builtin" and VISUAL.id is None and VISUAL.files == ()


def test_visual_skill_only_defaults_to_author_and_illustrator() -> None:
    authors = {"learning.write", "learning.visual"}
    assert authors <= DUTIES.keys()
    for duty in DUTIES:
        assert duty_guidance(duty) == ((SKILL, VISUAL) if duty in authors else (SKILL,))
    assert VISUAL not in duty_guidance("research.diagnose")
    assert not duty_guidance("unregistered")
