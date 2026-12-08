from http import HTTPStatus
from typing import Annotated

from fastapi import Depends

from mantle.core import context
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.principal import Principal


async def resolve_principal() -> Principal | None:
    """Return an anonymous identity until a credential resolver is installed."""
    return None


async def current_principal(
    principal: Annotated[Principal | None, Depends(resolve_principal)],
) -> Principal:
    if principal is None:
        raise MantleError(
            ErrorCode.UNAUTHENTICATED,
            "Authentication required",
            status_code=HTTPStatus.UNAUTHORIZED,
        )
    context.user_id.set(str(principal.user_id))
    context.device_id.set(str(principal.device_id) if principal.device_id is not None else None)
    return principal


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]
