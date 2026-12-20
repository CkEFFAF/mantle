"""Memory implementation of the tenant skill contract."""

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .events_fakes import _MemoryUnitOfWork
from .protocol import InvalidUnitOfWork, UnitOfWork
from .skills_protocol import (
    InvalidSkill,
    ResolvedSkill,
    Skill,
    SkillBinding,
    SkillConflict,
    SkillNotFound,
    check_catalog,
    check_skill,
    resolve_bindings,
)


def _unit(ctx: TenantContext, work: UnitOfWork | None) -> _MemoryUnitOfWork | None:
    if work is None:
        return None
    if not isinstance(work, _MemoryUnitOfWork) or not work.active or work.tenant != ctx:
        raise InvalidUnitOfWork
    return work


class InMemorySkillStore:
    def __init__(self, builtins: Mapping[str, Skill] | None = None) -> None:
        self._catalog = check_catalog(builtins)
        self.bots: set[tuple[UUID, UUID]] = set()
        self.files: set[tuple[UUID, UUID]] = set()
        self._skills: dict[tuple[UUID, UUID], Skill] = {}
        self._bindings: dict[tuple[UUID, UUID], tuple[SkillBinding, ...]] = {}

    def _visible(self, owner: UUID, skill: Skill) -> Skill:
        return replace(
            skill, files=tuple(file for file in skill.files if (owner, file) in self.files)
        )

    def _editable(self, owner: UUID, skill_id: UUID, expected: int) -> Skill:
        current = self._skills.get((owner, skill_id))
        if current is None:
            raise SkillNotFound
        if current.version != expected or any(
            ref.skill_id == skill_id
            for (user, _), bindings in self._bindings.items()
            if user == owner
            for ref in bindings
        ):
            raise SkillConflict
        return current

    async def skills(self, ctx: TenantContext) -> list[Skill]:
        return sorted(
            (
                self._visible(owner, skill)
                for (owner, _), skill in self._skills.items()
                if owner == ctx.user_id
            ),
            key=lambda item: item.name,
        )

    async def get(
        self, ctx: TenantContext, skill_id: UUID, *, work: UnitOfWork | None = None
    ) -> Skill:
        _unit(ctx, work)
        found = self._skills.get((ctx.user_id, skill_id))
        if found is None:
            raise SkillNotFound
        return self._visible(ctx.user_id, found)

    async def save(
        self, ctx: TenantContext, skill: Skill, now: datetime, *, expected: int | None = None
    ) -> Skill:
        check_skill(skill)
        if skill.id is None:
            raise InvalidSkill
        owner = ctx.user_id
        key = (owner, skill.id)
        current = None if expected is None else self._editable(owner, skill.id, expected)
        if any((owner, file) not in self.files for file in skill.files):
            raise SkillNotFound
        if current is not None and current.source != skill.source:
            raise InvalidSkill
        if (current is None and key in self._skills) or any(
            user == owner and key_id != skill.id and other.name == skill.name
            for (user, key_id), other in self._skills.items()
        ):
            raise SkillConflict
        saved = replace(
            skill,
            created_at=current.created_at if current else now,
            updated_at=now,
            version=current.version + 1 if current else 1,
        )
        self._skills[key] = saved
        return saved

    async def delete(self, ctx: TenantContext, skill_id: UUID, expected: int) -> None:
        self._editable(ctx.user_id, skill_id, expected)
        del self._skills[(ctx.user_id, skill_id)]

    async def bindings(
        self, ctx: TenantContext, bot_id: UUID, *, work: UnitOfWork | None = None
    ) -> tuple[SkillBinding, ...]:
        _unit(ctx, work)
        key = (ctx.user_id, bot_id)
        if key not in self.bots:
            raise SkillNotFound
        return self._bindings.get(key, ())

    def _resolve(
        self, owner: UUID, bindings: tuple[SkillBinding, ...]
    ) -> tuple[ResolvedSkill, ...]:
        personal = {
            skill_id: self._visible(user, item)
            for (user, skill_id), item in self._skills.items()
            if user == owner
        }
        return resolve_bindings(bindings, self._catalog, personal)

    async def set_bindings(
        self,
        ctx: TenantContext,
        bot_id: UUID,
        bindings: tuple[SkillBinding, ...],
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> tuple[SkillBinding, ...]:
        previous = await self.bindings(ctx, bot_id, work=work)
        self._resolve(ctx.user_id, bindings)
        key = (ctx.user_id, bot_id)
        unit = _unit(ctx, work)
        if unit:
            unit.undo.append(lambda: self._bindings.__setitem__(key, previous))
        self._bindings[key] = bindings
        return bindings

    async def resolved(
        self, ctx: TenantContext, bot_id: UUID, *, work: UnitOfWork | None = None
    ) -> tuple[ResolvedSkill, ...]:
        return self._resolve(ctx.user_id, await self.bindings(ctx, bot_id, work=work))
