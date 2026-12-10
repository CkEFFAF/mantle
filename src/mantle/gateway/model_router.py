"""Build the process-wide model router from the stores and the credential cipher."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from hashlib import sha256
from uuid import UUID

from fastapi import FastAPI, Request

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.models.gateway import (
    Adapter,
    Attribution,
    CatalogEntry,
    LimitReached,
    ModelRouter,
    NoRouteAvailable,
    RouteRequest,
    profile_layer,
)
from mantle.models.health import HealthBoard
from mantle.models.protocol import ModelMessage, ModelRequest, ToolCall, ToolSpec
from mantle.runtime.model import (
    CallRef,
    ModelCall,
    ModelPiece,
    ModelReply,
    ModelUnavailable,
    UsageLimitHit,
)
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.providers import PostgresInstanceProviderStore, PostgresProviderStore
from mantle.substrate.routing import PostgresRoutingStore
from mantle.substrate.usage import PostgresUsageStore

from .authentication import identity_database
from .routes.providers import account_adapter


def build_router(app: FastAPI, database: Database, clock: Clock) -> ModelRouter:
    providers = PostgresProviderStore(database, PostgresEventLog(database, clock))
    instance = PostgresInstanceProviderStore(database)

    async def catalog(ctx: TenantContext) -> list[CatalogEntry]:
        accounts = await providers.list_accounts(ctx)
        choices = await providers.enabled(ctx)
        models = await instance.list_models()
        return [
            CatalogEntry(
                account.id,
                account.kind,
                account.adapter,
                model.model,
                model.info,
                model.prices,
                choices.get((account.id, model.model), True),
            )
            for account in accounts
            if account.status != "invalid"
            for model in models
            if model.adapter == account.adapter
        ]

    @asynccontextmanager
    async def open_account(ctx: TenantContext, account_id: UUID) -> AsyncIterator[Adapter]:
        account, sealed = await providers.credential(ctx, account_id)
        async with account_adapter(app, account, sealed) as adapter:
            yield adapter

    return ModelRouter(
        clock=clock,
        routing=PostgresRoutingStore(database),
        usage=PostgresUsageStore(database, PostgresEventLog(database, clock)),
        catalog=catalog,
        open_account=open_account,
        health=HealthBoard(clock),
    )


async def model_router(request: Request) -> ModelRouter:
    """The app's router; health, stickiness and limit holds live as long as the process."""
    return process_router(request.app, await identity_database(request))


def process_router(app: FastAPI, database: Database) -> ModelRouter:
    found: ModelRouter | None = getattr(app.state, "model_router", None)
    if found is None:
        clock: Clock = app.state.routing_clock
        found = build_router(app, database, clock)
        app.state.model_router = found
    return found


class RouterCaller:
    """Adapt the model router to the runtime's ``ModelCaller`` contract."""

    def __init__(self, router: ModelRouter) -> None:
        self._router = router

    async def stream(self, ctx: TenantContext, call: ModelCall) -> AsyncIterator[ModelPiece]:
        session = call.conversation_id or call.task_id
        request = ModelRequest(
            "",
            tuple(
                ModelMessage(
                    m.role,
                    m.content,
                    tuple(ToolCall(c.id, c.name, c.arguments) for c in m.tool_calls),
                    m.tool_call_id,
                )
                for m in call.messages
            ),
            response_format="json_object" if call.profile == "classify" else "text",
            tools=tuple(ToolSpec(t.name, t.description, t.parameters) for t in call.tools),
            max_output_tokens=call.max_output_tokens,
            session_id=None
            if session is None
            else sha256(ctx.user_id.bytes + session.bytes).hexdigest(),
        )
        route = RouteRequest(
            call.profile,
            request,
            Attribution(call.bot_id, call.scope_id, call.task_id, call.run_id),
            sticky_key=None if call.run_id is None else str(call.run_id),
            layers=(profile_layer(call.bot_profiles),),
        )
        try:
            async for delta in self._router.stream(ctx, route):
                if delta.kind != "done":
                    yield ModelPiece(delta.kind, delta.text)
                    continue
                assert delta.routed is not None
                response = delta.routed.response
                yield ModelPiece(
                    "done",
                    reply=ModelReply(
                        response.content,
                        tuple(CallRef(c.id, c.name, c.arguments) for c in response.tool_calls),
                        delta.routed.model,
                        response.reasoning,
                    ),
                )
        except NoRouteAvailable:
            raise ModelUnavailable from None
        except LimitReached:
            raise UsageLimitHit from None
