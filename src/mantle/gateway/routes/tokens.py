"""Manage personal access tokens from a browser session."""

from dataclasses import asdict
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, FastAPI, Query, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from mantle.auth.tokens import IssuedToken
from mantle.core.errors import ErrorEnvelope
from mantle.core.principal import Grant, GrantConfirmation
from mantle.substrate.auth_protocol import TokenListing
from mantle.substrate.protocol import UnitOfWork

from ..authentication import BrowserPrincipal, RecentPrincipal, TokenDependency
from ..idempotency import IdempotentRequest, WriteResponse

router = APIRouter(prefix="/v1/tokens", tags=["tokens"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Browser session or recent confirmation required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification or scope delegation denied"},
    422: {"model": ErrorEnvelope, "description": "Invalid request or mismatched idempotency key"},
    503: {"model": ErrorEnvelope, "description": "Authentication storage unavailable"},
}
_IDEMPOTENCY_CONFLICT = {"model": ErrorEnvelope, "description": "Write already in progress"}


class GrantInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope_pattern: str = Field(min_length=1, max_length=1024)
    ops: tuple[Annotated[str, Field(min_length=1, max_length=1040)], ...] = Field(
        min_length=1, max_length=32
    )
    confirm: GrantConfirmation = "never"


class CreateTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    expires_at: AwareDatetime
    grants: tuple[GrantInput, ...] = Field(min_length=1, max_length=32)


class TokenReply(BaseModel):
    id: UUID
    name: str
    prefix: str
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None
    grants: tuple[Grant, ...]

    @classmethod
    def from_token(cls, token: TokenListing | IssuedToken) -> "TokenReply":
        return cls(**asdict(token.info), grants=token.grants)


class CreatedTokenReply(TokenReply):
    token: str | None
    secret_shown: bool = False


class TokenPageReply(BaseModel):
    items: list[TokenReply]
    next_cursor: UUID | None


@router.get("", responses=_ERRORS)
async def list_tokens(
    response: Response,
    principal: BrowserPrincipal,
    service: TokenDependency,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: UUID | None = None,
) -> TokenPageReply:
    page = await service.list(principal, limit=limit, cursor=cursor)
    response.headers["Cache-Control"] = "no-store"
    return TokenPageReply(
        items=[TokenReply.from_token(item) for item in page.items], next_cursor=page.next_cursor
    )


@router.post(
    "",
    status_code=201,
    response_model=CreatedTokenReply,
    openapi_extra={"x-mantle-step-up": True, "x-mantle-idempotent": True},
    responses={
        **_ERRORS,
        400: {"model": ErrorEnvelope, "description": "Unreadable request body"},
        409: _IDEMPOTENCY_CONFLICT,
    },
)
async def create_token(
    body: CreateTokenRequest,
    principal: RecentPrincipal,
    service: TokenDependency,
    idem: IdempotentRequest,
) -> Response:
    grants = tuple(Grant(item.scope_pattern, item.ops, item.confirm) for item in body.grants)

    async def write(work: UnitOfWork | None) -> WriteResponse:
        issued = await service.create(principal, body.name, body.expires_at, grants, work=work)
        created = CreatedTokenReply(
            **TokenReply.from_token(issued).model_dump(), token=issued.token
        )
        return WriteResponse(201, created.model_dump(mode="json"))

    response = await idem.execute(
        principal.tenant(), body.model_dump(mode="json"), write, secret_fields=frozenset({"token"})
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.delete(
    "/{token_id}",
    status_code=204,
    openapi_extra={"x-mantle-idempotent": True},
    responses={
        **_ERRORS,
        404: {"model": ErrorEnvelope, "description": "Access token unavailable"},
        409: _IDEMPOTENCY_CONFLICT,
    },
)
async def revoke_token(
    token_id: UUID, principal: BrowserPrincipal, service: TokenDependency, idem: IdempotentRequest
) -> Response:
    async def write(work: UnitOfWork | None) -> WriteResponse:
        await service.revoke(principal, token_id, work=work)
        return WriteResponse(204, None)

    response = await idem.execute(principal.tenant(), None, write)
    response.headers["Cache-Control"] = "no-store"
    return response


def install(app: FastAPI) -> None:
    app.include_router(router)
