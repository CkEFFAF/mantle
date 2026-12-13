"""Private working copies, versioned origins and owner-bound handoff references."""

from datetime import datetime
from typing import Annotated, Literal, Protocol, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .layouts_protocol import LayoutDraft, validate_layout
from .protocol import UnitOfWork

Kind = Literal["bot", "workflow", "record_schema", "layout", "prompt"]
Name = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=60, pattern=r"^[^\x00-\x1f]+$"
    ),
]
Text = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=4000, pattern=r"^[^\x00]+$"),
]
Scope = Annotated[str, StringConstraints(min_length=3, max_length=1024, pattern=r"^[^\x00]+$")]
Version = Annotated[int, Field(ge=1, le=2147483647)]


class Missing(LookupError):
    """An unavailable resource, including attempts to write a builtin."""


class Stale(ValueError):
    """A different version was displayed."""


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=False)


class BotBody(Model):
    role: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,31}$")]
    version: Version
    instructions: Text


class LayoutBody(Model):
    scope_id: Scope | None = None
    tree: JsonObject

    def draft(self, name: str) -> LayoutDraft:
        return LayoutDraft(self.scope_id, name, self.tree, False)

    @model_validator(mode="after")
    def valid(self) -> Self:
        validate_layout(self.draft("Snapshot"))
        return self


class PromptBody(Model):
    text: Text


class WorkflowBody(Model):
    steps: list[Name] = Field(min_length=1, max_length=40)


class SchemaBody(Model):
    fields: list[Name] = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if len(set(self.fields)) != len(self.fields):
            raise ValueError("Duplicate field")
        return self


_BODIES: dict[Kind, type[Model]] = {
    "bot": BotBody,
    "layout": LayoutBody,
    "prompt": PromptBody,
    "workflow": WorkflowBody,
    "record_schema": SchemaBody,
}


class Draft(Model):
    name: Name
    kind: Kind
    body: JsonObject

    @model_validator(mode="after")
    def validate_body(self) -> Self:
        checked = _BODIES[self.kind].model_validate(self.body)
        if checked.model_dump(mode="json", exclude_none=True) != self.body:
            raise ValueError("Use canonical field values")
        return self


class Template(Draft):
    id: UUID
    version: Version
    source: Literal["builtin", "user", "plugin"]


class Instance(Draft):
    id: UUID
    template_id: UUID
    version: Version
    latest: Version | None
    created_at: datetime


class Reference(Model):
    kind: Literal["conversation", "task", "file", "record", "selection"]
    id: UUID | None = None
    text: Text | None = None

    @model_validator(mode="after")
    def shape(self) -> Self:
        if (self.kind == "selection") != (self.text is not None) or (self.id is not None) == (
            self.text is not None
        ):
            raise ValueError("A selection needs text and other references need an id")
        return self


class Packet(Model):
    refs: list[Reference] = Field(max_length=25)
    summary: Text
    next_step: Text | None = None
    to_bot: UUID | None = None
    to_device: UUID | None = None
    layout: LayoutBody | None = None

    @model_validator(mode="after")
    def destination(self) -> Self:
        if (
            (self.to_bot is None) == (self.to_device is None)
            or self.to_bot is not None
            and self.layout is not None
        ):
            raise ValueError("Choose a single destination")
        if (
            len(set(self.refs)) != len(self.refs)
            or sum(len(ref.text or "") for ref in self.refs) > 6000
        ):
            raise ValueError("Repeated or oversized reference")
        return self


class Handoff(Model):
    id: UUID
    packet: Packet
    created_at: datetime


class ContinuityStore(Protocol):
    async def templates(self, ctx: TenantContext, after: UUID | None, limit: int) -> list[Template]:
        """Page through builtins and the caller's own templates by ascending id."""

    async def get(
        self, ctx: TenantContext, key: UUID, *, work: UnitOfWork | None = None
    ) -> Template:
        """Read one visible template or raise Missing."""

    async def save(
        self,
        ctx: TenantContext,
        key: UUID,
        draft: Draft,
        expected: int | None,
        *,
        work: UnitOfWork | None = None,
    ) -> Template:
        """Create a personal template or replace the expected version of the same kind."""

    async def delete(
        self, ctx: TenantContext, key: UUID, expected: int, *, work: UnitOfWork | None = None
    ) -> None:
        """Delete the expected personal version without removing existing copies."""

    async def instances(
        self, ctx: TenantContext, before: UUID | None, limit: int
    ) -> list[Instance]:
        """Page through private snapshots, newest first, with visible origin versions."""

    async def remember(
        self, ctx: TenantContext, instance: Instance, *, work: UnitOfWork | None = None
    ) -> None:
        """Save a snapshot only if its source version and content still match."""

    async def forget(
        self, ctx: TenantContext, key: UUID, *, work: UnitOfWork | None = None
    ) -> None:
        """Remove a snapshot without deleting its instantiated bot or layout."""

    async def transfer(
        self, ctx: TenantContext, handoff: Handoff, *, work: UnitOfWork | None = None
    ) -> None:
        """Validate the references in the write transaction. Only device packets persist."""

    async def handoff(self, ctx: TenantContext, key: UUID) -> Handoff:
        """Open a private link and revalidate its device, resources and layout."""

    async def withdraw(
        self, ctx: TenantContext, key: UUID, *, work: UnitOfWork | None = None
    ) -> None:
        """Revoke a private device link owned by the caller."""
