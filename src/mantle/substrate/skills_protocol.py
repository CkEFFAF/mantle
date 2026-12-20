"""Personal skills and ordered explicit Bot grants (0011 §2.1)."""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork

type SkillSource = Literal["user", "builtin", "imported"]
MAX_SKILLS = 16
MAX_PINNED = 2
MAX_FILES = 16


class SkillNotFound(LookupError):
    pass


class SkillConflict(ValueError):
    pass


class InvalidSkill(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Skill:
    id: UUID | None
    name: str
    description: str = field(repr=False)
    body: str = field(repr=False)
    files: tuple[UUID, ...] = ()
    source: SkillSource = "user"
    version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class SkillBinding:
    skill_id: UUID | None = None
    builtin: str | None = None
    pinned: bool = False


@dataclass(frozen=True, slots=True)
class ResolvedSkill:
    skill: Skill
    pinned: bool


def is_skill_name(name: str) -> bool:
    return len(name) <= 40 and re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", name) is not None


def check_skill(skill: Skill) -> None:
    if (
        skill.source not in ("builtin", "user", "imported")
        or (skill.id is None) != (skill.source == "builtin")
        or skill.name.startswith("mantle-") != (skill.source == "builtin")
        or not is_skill_name(skill.name)
        or not skill.description.strip()
        or len(skill.description) > 300
        or not skill.body.strip()
        or len(skill.body) > 20_000
        or "\0" in skill.description
        or "\0" in skill.body
        or len(skill.files) > MAX_FILES
        or len(set(skill.files)) != len(skill.files)
        or (skill.source == "builtin" and skill.files)
        or skill.version < 1
    ):
        raise InvalidSkill


def check_catalog(builtins: Mapping[str, Skill] | None) -> dict[str, Skill]:
    result = dict(builtins or {})
    for name, skill in result.items():
        if name != skill.name or skill.source != "builtin":
            raise InvalidSkill
        check_skill(skill)
    return result


def check_bindings(bindings: tuple[SkillBinding, ...], catalog: Mapping[str, Skill]) -> None:
    refs = {(item.skill_id, item.builtin) for item in bindings}
    if (
        len(bindings) > MAX_SKILLS
        or sum(item.pinned for item in bindings) > MAX_PINNED
        or len(refs) != len(bindings)
    ):
        raise InvalidSkill
    for item in bindings:
        if (item.skill_id is None) == (item.builtin is None):
            raise InvalidSkill
        if item.builtin is not None and item.builtin not in catalog:
            raise SkillNotFound


def resolve_bindings(
    bindings: tuple[SkillBinding, ...], catalog: Mapping[str, Skill], personal: Mapping[UUID, Skill]
) -> tuple[ResolvedSkill, ...]:
    check_bindings(bindings, catalog)
    result = []
    for item in bindings:
        if item.builtin is not None:
            skill = catalog[item.builtin]
        elif item.skill_id is not None and item.skill_id in personal:
            skill = personal[item.skill_id]
        else:
            raise SkillNotFound
        result.append(ResolvedSkill(skill, item.pinned))
    return tuple(result)


class SkillStore(Protocol):
    async def skills(self, ctx: TenantContext) -> list[Skill]: ...
    async def get(
        self, ctx: TenantContext, skill_id: UUID, *, work: UnitOfWork | None = None
    ) -> Skill: ...
    async def save(
        self, ctx: TenantContext, skill: Skill, now: datetime, *, expected: int | None = None
    ) -> Skill: ...
    async def delete(self, ctx: TenantContext, skill_id: UUID, expected: int) -> None: ...
    async def bindings(
        self, ctx: TenantContext, bot_id: UUID, *, work: UnitOfWork | None = None
    ) -> tuple[SkillBinding, ...]: ...
    async def set_bindings(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        bindings: tuple[SkillBinding, ...],
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> tuple[SkillBinding, ...]:
        """Within BotChanges, which owns the Bot version check, increment and audit."""
        ...

    async def resolved(
        self, ctx: TenantContext, bot_id: UUID, *, work: UnitOfWork | None = None
    ) -> tuple[ResolvedSkill, ...]: ...
