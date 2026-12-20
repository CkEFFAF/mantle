"""Compose built-in skill definitions at the gateway boundary."""

from mantle.daily.skills import SKILL as DAILY
from mantle.learning.duties import DUTIES
from mantle.learning.skills import SKILL as LEARNING
from mantle.learning.skills import VISUAL
from mantle.research.skills import SKILL as RESEARCH
from mantle.substrate.duties_protocol import DIAGNOSE
from mantle.substrate.skills_protocol import Skill

BUILTINS: dict[str, Skill] = {skill.name: skill for skill in (LEARNING, RESEARCH, DAILY, VISUAL)}
DUTY_SKILLS: dict[str, tuple[str, ...]] = {
    **{duty: (LEARNING.name,) for duty in DUTIES},
    "learning.write": (LEARNING.name, VISUAL.name),
    "learning.visual": (LEARNING.name, VISUAL.name),
    DIAGNOSE: (RESEARCH.name,),
}


def duty_guidance(duty: str) -> tuple[Skill, ...]:
    """Assignment-scoped defaults never attach instructions to unrelated tasks."""
    return tuple(BUILTINS[slug] for slug in DUTY_SKILLS.get(duty, ()))
