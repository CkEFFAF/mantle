"""Private skill CRUD. Only explicit library IDs can become attachments."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Literal
from uuid import UUID

from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.substrate.skills_protocol import (
    InvalidSkill,
    Skill,
    SkillConflict,
    SkillNotFound,
    SkillStore,
    check_skill,
)


@dataclass(frozen=True, slots=True)
class SkillLibrary:
    store: SkillStore
    builtins: Mapping[str, Skill]
    clock: Clock
    ids: IdSource

    async def all(self, ctx: TenantContext) -> list[Skill]:
        return [*self.builtins.values(), *await self.store.skills(ctx)]

    async def get(self, ctx: TenantContext, reference: str) -> Skill:
        if reference in self.builtins:
            return self.builtins[reference]
        try:
            key = UUID(reference)
        except ValueError:
            raise SkillNotFound from None
        if str(key) != reference:
            raise SkillNotFound
        return await self.store.get(ctx, key)

    async def create(
        self,
        ctx: TenantContext,
        name: str,
        description: str,
        body: str,
        *,
        files: tuple[UUID, ...] = (),
        source: Literal["user", "imported"] = "user",
    ) -> Skill:
        if source not in ("user", "imported") or name in self.builtins:
            raise InvalidSkill
        skill = Skill(self.ids(), name, description, body, files, source)
        check_skill(skill)
        return await self.store.save(ctx, skill, self.clock.now())

    async def copy(
        self, ctx: TenantContext, reference: str, name: str, *, version: int | None = None
    ) -> Skill:
        original = await self.get(ctx, reference)
        if version is not None and version != original.version:
            raise SkillConflict
        return await self.create(
            ctx, name, original.description, original.body, files=original.files
        )

    async def update(
        self,
        ctx: TenantContext,
        reference: str,
        version: int,
        *,
        name: str | None = None,
        description: str | None = None,
        body: str | None = None,
        files: tuple[UUID, ...] | None = None,
    ) -> Skill:
        current = await self.get(ctx, reference)
        if current.id is None or current.version != version:
            raise SkillConflict
        if (name, description, body, files) == (None, None, None, None):
            raise InvalidSkill
        updated = replace(
            current,
            name=current.name if name is None else name,
            description=current.description if description is None else description,
            body=current.body if body is None else body,
            files=current.files if files is None else files,
        )
        check_skill(updated)
        return await self.store.save(ctx, updated, self.clock.now(), expected=version)

    async def delete(self, ctx: TenantContext, reference: str, version: int) -> None:
        current = await self.get(ctx, reference)
        if current.id is None or current.version != version:
            raise SkillConflict
        await self.store.delete(ctx, current.id, version)
