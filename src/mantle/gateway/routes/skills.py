"""Browser-only management of personal skills and copies of shipped guidance."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.runtime.skill_library import SkillLibrary
from mantle.substrate.skills import PostgresSkillStore
from mantle.substrate.skills_protocol import (
    MAX_FILES,
    InvalidSkill,
    Skill,
    SkillConflict,
    SkillNotFound,
    SkillSource,
)

from ..authentication import BrowserPrincipal, identity_database
from ..skills import BUILTINS

router = APIRouter(
    prefix="/v1/skills",
    tags=["skills"],
    responses={status: {"model": ErrorEnvelope} for status in (401, 403, 404, 409, 422)},
)
_META = {"x-mantle-idempotent": False}
Name = Annotated[str, Field(min_length=1, max_length=40)]
Description = Annotated[str, Field(min_length=1, max_length=300)]
Markdown = Annotated[str, Field(min_length=1, max_length=20_000)]
Version = Annotated[int, Field(strict=True, ge=1, le=2_147_483_647)]
Files = Annotated[tuple[UUID, ...], Field(max_length=MAX_FILES)]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    @model_validator(mode="before")
    @classmethod
    def reject_unknown_keys(cls, data: object) -> object:
        # The shared error handler returns validation paths. Never reflect arbitrary keys.
        if isinstance(data, dict) and data.keys() - cls.model_fields.keys():
            raise ValueError("Unsupported skill fields")
        return data


class CreateSkill(_Input):
    name: Name
    description: Description = Field(repr=False)
    body: Markdown = Field(repr=False)
    files: Files = ()
    source: Literal["user", "imported"] = "user"


class UpdateSkill(_Input):
    version: Version
    name: Name | None = None
    description: Description | None = Field(default=None, repr=False)
    body: Markdown | None = Field(default=None, repr=False)
    files: Files | None = None

    @model_validator(mode="after")
    def check_patch(self) -> Self:
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("Omit unchanged fields")
        return self


class CopySkill(_Input):
    name: Name
    version: Version | None = None


class SkillSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID | None
    name: str
    description: str = Field(repr=False)
    source: SkillSource
    version: int
    created_at: datetime | None
    updated_at: datetime | None


@contextmanager
def _errors(response: Response) -> Iterator[None]:
    response.headers["Cache-Control"] = "private, no-store"
    try:
        yield
    except SkillNotFound:
        raise MantleError(
            ErrorCode.NOT_FOUND, "Skill or file unavailable", status_code=404
        ) from None
    except SkillConflict:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "Skill changed, in use or read-only", status_code=409
        ) from None
    except InvalidSkill:
        raise MantleError(ErrorCode.VALIDATION_FAILED, "Invalid skill", status_code=422) from None


async def library(request: Request) -> SkillLibrary:
    return SkillLibrary(
        PostgresSkillStore(await identity_database(request), BUILTINS),
        BUILTINS,
        request.app.state.skill_clock,
        request.app.state.skill_ids,
    )


Service = Annotated[SkillLibrary, Depends(library)]


@router.get("", openapi_extra=_META)
async def list_skills(
    principal: BrowserPrincipal, service: Service, response: Response
) -> list[SkillSummary]:
    """Address built-ins by name and personal skills by UUID."""
    with _errors(response):
        return [SkillSummary.model_validate(row) for row in await service.all(principal.tenant())]


@router.get("/{reference}", openapi_extra=_META)
async def get_skill(
    reference: str, principal: BrowserPrincipal, service: Service, response: Response
) -> Skill:
    with _errors(response):
        return await service.get(principal.tenant(), reference)


@router.post("", status_code=201, openapi_extra=_META)
async def create_skill(
    body: CreateSkill, principal: BrowserPrincipal, service: Service, response: Response
) -> Skill:
    """Supply imported Markdown inline and identify library attachments by UUID."""
    with _errors(response):
        return await service.create(
            principal.tenant(),
            body.name,
            body.description,
            body.body,
            files=body.files,
            source=body.source,
        )


@router.post("/{reference}/copy", status_code=201, openapi_extra=_META)
async def copy_skill(
    reference: str,
    body: CopySkill,
    principal: BrowserPrincipal,
    service: Service,
    response: Response,
) -> Skill:
    with _errors(response):
        return await service.copy(principal.tenant(), reference, body.name, version=body.version)


@router.patch("/{reference}", openapi_extra=_META)
async def update_skill(
    reference: str,
    body: UpdateSkill,
    principal: BrowserPrincipal,
    service: Service,
    response: Response,
) -> Skill:
    with _errors(response):
        return await service.update(
            principal.tenant(),
            reference,
            body.version,
            name=body.name,
            description=body.description,
            body=body.body,
            files=body.files,
        )


@router.delete("/{reference}", status_code=204, openapi_extra=_META)
async def delete_skill(
    reference: str,
    version: Annotated[int, Query(ge=1, le=2_147_483_647)],
    principal: BrowserPrincipal,
    service: Service,
    response: Response,
) -> None:
    with _errors(response):
        await service.delete(principal.tenant(), reference, version)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.skill_clock = clock
    app.state.skill_ids = ids
    app.include_router(router)
