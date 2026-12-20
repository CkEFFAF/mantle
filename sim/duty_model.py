"""A scripted, offline model router for exercising the real gateway caller and duty worker."""

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.models.gateway import RouteDelta, RoutedResponse, RouteRequest
from mantle.models.protocol import ModelResponse


class DutyModel:
    def __init__(
        self, script: Callable[[TenantContext, RouteRequest], Awaitable[JsonObject]]
    ) -> None:
        self.script = script
        self.calls: list[RouteRequest] = []

    async def stream(self, ctx: TenantContext, route: RouteRequest) -> AsyncIterator[RouteDelta]:
        self.calls.append(route)
        answer = await self.script(ctx, route)
        response = ModelResponse(json.dumps(answer), 1, 1)
        yield RouteDelta("done", routed=RoutedResponse(response, UUID(int=1), "simulation", ()))
