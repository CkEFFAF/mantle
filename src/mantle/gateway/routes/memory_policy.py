"""Browser-only controls for the signed-in owner's automatic memory work."""

from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Request, Response

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.substrate.memory_policy import (
    MemoryPolicy,
    PostgresMemoryPolicyStore,
    StaleMemoryPolicy,
)
from mantle.substrate.protocol import UnitOfWork

from ..authentication import BrowserPrincipal, identity_database
from ..idempotency import IdempotentRequest, WriteResponse

router = APIRouter(prefix="/v1/memory", tags=["memory"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Browser session or CSRF verification required"},
    404: {"model": ErrorEnvelope, "description": "Memory settings unavailable"},
    409: {"model": ErrorEnvelope, "description": "Settings changed"},
    422: {"model": ErrorEnvelope, "description": "Invalid memory settings"},
}


async def _store(request: Request) -> PostgresMemoryPolicyStore:
    if not request.app.state.local_background_models:
        raise MantleError(ErrorCode.NOT_FOUND, "Memory settings unavailable", status_code=404)
    return PostgresMemoryPolicyStore(await identity_database(request))


Store = Annotated[PostgresMemoryPolicyStore, Depends(_store)]


@router.get("/settings", openapi_extra={"x-mantle-idempotent": False}, responses=_ERRORS)
async def get_memory_settings(
    response: Response, principal: BrowserPrincipal, store: Store
) -> MemoryPolicy:
    response.headers["Cache-Control"] = "private, no-store"
    return await store.get(principal.tenant())


@router.put(
    "/settings",
    openapi_extra={"x-mantle-idempotent": True},
    responses=_ERRORS,
    response_model=MemoryPolicy,
)
async def set_memory_settings(
    body: MemoryPolicy, principal: BrowserPrincipal, store: Store, idem: IdempotentRequest
) -> Response:
    ctx = principal.tenant()

    async def save(work: UnitOfWork | None) -> WriteResponse:
        try:
            result = await store.save(ctx, body, work=work)
        except StaleMemoryPolicy:
            raise MantleError(
                ErrorCode.VERSION_CONFLICT, "Memory settings changed", status_code=409
            ) from None
        return WriteResponse(200, result.model_dump(mode="json"))

    result = await idem.execute(ctx, body.model_dump(mode="json"), save)
    result.headers["Cache-Control"] = "private, no-store"
    return result


def install(app: FastAPI) -> None:
    app.include_router(router)
