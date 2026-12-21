"""Compact read-only archive lookups. Keep search terms out of URLs and access logs."""

from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.substrate.research_lookup import PostgresResearchLookup
from mantle.substrate.research_lookup_protocol import LINK_KINDS, ResearchEntry, ResearchLookup
from mantle.substrate.research_protocol import ResearchNotFound

from ..authentication import CurrentPrincipal, identity_database
from .research import authorize_research_project

router = APIRouter(
    prefix="/v1/research",
    tags=["research"],
    responses={status: {"model": ErrorEnvelope} for status in (401, 403, 404, 422)},
)

type Operation = Literal[
    "research.ideas", "research.idea", "research.variant", "research.search", "research.backlinks"
]


class LookupBody(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, strict=True)
    scope: str = Field(min_length=1, max_length=1024)
    operation: Operation
    id: str | None = Field(default=None, pattern=r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
    q: str | None = Field(default=None, min_length=1, max_length=200, repr=False)
    kind: str | None = None

    @model_validator(mode="before")
    @classmethod
    def known_fields(cls, data: object) -> object:
        # An extra field name would otherwise be reflected in the gateway's error locations.
        if isinstance(data, dict) and set(data).difference(cls.model_fields):
            raise ValueError("Unexpected lookup field")
        return data

    @model_validator(mode="after")
    def arguments(self) -> Self:
        fields = self.model_fields_set - {"scope", "operation"}
        if self.operation == "research.search":
            if fields == {"q"} and self.q and self.q.strip() and "\0" not in self.q:
                return self
        elif self.operation == "research.ideas":
            if not fields:
                return self
        elif self.id:
            if fields == {"id"}:
                return self
            if (
                self.operation == "research.backlinks"
                and fields == {"id", "kind"}
                and self.kind in LINK_KINDS
            ):
                return self
        raise ValueError("Invalid lookup arguments")


class LookupReply(BaseModel):
    scope: str
    operation: Operation
    items: list[ResearchEntry]


async def research_lookup(request: Request) -> ResearchLookup:
    return PostgresResearchLookup(await identity_database(request))


@router.post("/lookup", openapi_extra={"x-mantle-idempotent": False})
async def lookup(
    body: LookupBody,
    request: Request,
    principal: CurrentPrincipal,
    service: Annotated[ResearchLookup, Depends(research_lookup)],
    response: Response,
) -> LookupReply:
    """Read up to 30 untrusted summaries from one active owned project."""
    response.headers["Cache-Control"] = "private, no-store"
    await authorize_research_project(
        request, principal, GrantOperation.EXPERIMENTS_READ, body.scope
    )
    try:
        rows = await service.lookup(
            principal.tenant(),
            body.scope,
            body.operation,
            key=UUID(body.id) if body.id else None,
            query=body.q if body.operation == "research.search" else body.kind,
        )
    except ResearchNotFound:
        raise MantleError(
            ErrorCode.NOT_FOUND, "Research entry unavailable", status_code=404
        ) from None
    return LookupReply(scope=body.scope, operation=body.operation, items=rows)
