"""What the owner's yes to a permission request does before the bot goes on (0011 §1.4)."""

from uuid import UUID

from fastapi import Request

from mantle.core.principal import Principal
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.device_access_protocol import SDK_ACCESS

from .authentication import identity_database, require_step_up, token_service


async def grant_access(
    request: Request, principal: Principal, approval_id: UUID, decision: str
) -> None:
    """Turn on what was asked for. When that fails the request stays open and can be tried again."""
    if decision == "deny":
        return
    database = await identity_database(request)
    item = await PostgresDeviceAccessStore(database).get(principal.tenant(), approval_id)
    if (
        item is None
        or item.status != "pending"
        or item.review is None
        or item.review.elevate != SDK_ACCESS
        or item.review.expires_at <= request.app.state.device_clock.now()
    ):
        return
    from .routes.device_sdk import turn_on
    from .routes.devices import registry

    await require_step_up(request, principal)
    await turn_on(
        request,
        principal,
        await registry(request),
        await token_service(request),
        UUID(str(item.review.action["device"])),
    )
