"""Build the process-wide model router from the stores and the credential cipher."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import Request

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.models.gateway import Adapter, CatalogEntry, ModelRouter
from mantle.models.health import HealthBoard
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.providers import PostgresInstanceProviderStore, PostgresProviderStore
from mantle.substrate.routing import PostgresRoutingStore
from mantle.substrate.usage import PostgresUsageStore

from .authentication import identity_database
from .routes.providers import account_adapter


def build_router(request: Request, database: Database, clock: Clock) -> ModelRouter:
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
        async with account_adapter(request, account, sealed) as adapter:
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
    found: ModelRouter | None = getattr(request.app.state, "model_router", None)
    if found is None:
        database = await identity_database(request)
        clock: Clock = request.app.state.routing_clock
        found = build_router(request, database, clock)
        request.app.state.model_router = found
    return found
