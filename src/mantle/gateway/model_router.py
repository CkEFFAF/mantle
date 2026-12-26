"""Build the process-wide model router from the stores and the credential cipher."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from functools import partial
from hashlib import sha256
from uuid import UUID, uuid5

from fastapi import FastAPI, Request
from mantle_protocol.model_completion import (
    MODEL_COMPLETE,
    MODEL_ID_PREFIX,
    MODEL_TIMEOUT_S,
    LocalCompletionRequest,
    LocalCompletionResult,
    model_id_feature,
)
from pydantic import ValidationError

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.models.embedding import Embedder, EmbeddingGateway, EmbeddingUnavailable
from mantle.models.gateway import (
    CUT_SHORT,
    Adapter,
    Attribution,
    CatalogEntry,
    LimitReached,
    LocalBackgroundUnavailable,
    ModelRouter,
    NoRouteAvailable,
    RouteRequest,
    profile_layer,
)
from mantle.models.health import HealthBoard
from mantle.models.hosted_completion import OPENAI_BASE_URL
from mantle.models.local_completion import LocalCandidate, LocalCompletion
from mantle.models.protocol import (
    ModelMessage,
    ModelRequest,
    ProviderAuthError,
    ProviderError,
    ProviderUnavailable,
    ToolCall,
    ToolSpec,
)
from mantle.runtime.devices import DeviceOffline
from mantle.runtime.model import (
    CallRef,
    LocalModelUnavailable,
    ModelCall,
    ModelPiece,
    ModelReply,
    ModelUnavailable,
    UsageLimitHit,
)
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory_protocol import Embedding
from mantle.substrate.providers import PostgresInstanceProviderStore, PostgresProviderStore
from mantle.substrate.providers_protocol import AccountNotFound, ProviderAccount
from mantle.substrate.routing import PostgresRoutingStore
from mantle.substrate.usage import PostgresUsageStore

from .authentication import identity_database
from .device_work import LinkBridge
from .hosted_embeddings import OwnerEmbeddings
from .routes.providers import ANSWER_TIMEOUT, account_adapter

_LOGGER = logging.getLogger(__name__)


def _can_host_background(account: ProviderAccount) -> bool:
    return (
        account.kind == "user"
        and account.adapter == "openai"
        and account.base_url in (None, OPENAI_BASE_URL)
        and account.status != "invalid"
        and not account.allowed.get("bots")
        and not account.allowed.get("projects")
    )


def build_router(app: FastAPI, database: Database, clock: Clock) -> ModelRouter:
    events = PostgresEventLog(database, clock)
    usage = PostgresUsageStore(database, events)
    encoder: Embedder | None = app.state.embedder
    providers = PostgresProviderStore(database, events)
    instance = PostgresInstanceProviderStore(database)
    hosted = None
    if app.state.embedding_model is not None:
        hosted = OwnerEmbeddings(
            providers,
            app.state.credential_cipher,
            clock,
            app.state.embedding_model,
            app.state.embedding_http,
        )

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
                hosted_account_version=account.version if _can_host_background(account) else None,
            )
            for account in accounts
            if account.status != "invalid"
            for model in models
            if model.adapter == account.adapter and not model.info.get("retired")
        ]

    @asynccontextmanager
    async def open_account(ctx: TenantContext, account_id: UUID) -> AsyncIterator[Adapter]:
        account, sealed = await providers.credential(ctx, account_id)
        async with account_adapter(app, account, sealed, timeout=ANSWER_TIMEOUT) as adapter:
            yield adapter

    @asynccontextmanager
    async def open_hosted(ctx: TenantContext, account_id: UUID) -> AsyncIterator[Adapter]:
        try:
            account, sealed = await providers.credential(ctx, account_id)
        except AccountNotFound:
            raise ProviderUnavailable("The hosted fallback account is unavailable") from None
        if not _can_host_background(account):
            raise ProviderUnavailable("The hosted fallback account is unavailable")
        async with account_adapter(
            app, account, sealed, hosted=True, timeout=ANSWER_TIMEOUT
        ) as adapter:
            yield adapter

    local_enabled: bool = app.state.local_background_models
    return ModelRouter(
        clock=clock,
        routing=PostgresRoutingStore(database),
        usage=usage,
        catalog=catalog,
        open_account=open_account,
        health=HealthBoard(clock),
        embedding=EmbeddingGateway(encoder, usage, clock, hosted)
        if app.state.embedding_model is not None
        else None,
        local_completion=_local_completion(app, database, clock) if local_enabled else None,
        open_hosted=open_hosted if local_enabled else None,
        hosted_ids=app.state.provider_ids if local_enabled else None,
    )


def _local_completion(app: FastAPI, database: Database, clock: Clock) -> LocalCompletion:
    devices = LinkBridge(lambda: getattr(app.state, "device_links", None), database, clock)

    async def candidates(ctx: TenantContext, run_id: UUID | None) -> list[LocalCandidate]:
        invocation = run_id or app.state.work_ids()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + MODEL_TIMEOUT_S

        async def complete(
            device_id: UUID, model_id: str, request: LocalCompletionRequest
        ) -> LocalCompletionResult:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise ProviderUnavailable("The deadline for device inference has passed")
            try:
                output = await devices.invoke(
                    ctx,
                    device_id,
                    MODEL_COMPLETE,
                    request.model_copy(update={"model_id": model_id}).model_dump(mode="json"),
                    run_id=invocation,
                    timeout_s=remaining,
                )
                if output.ok:
                    result = LocalCompletionResult.model_validate(output.data)
                    if model_id_feature(result.model) == model_id:
                        return result
            except (DeviceOffline, ValidationError):
                pass
            raise ProviderUnavailable("The device's local model is unavailable")

        found = []
        for device in await devices.devices(ctx):
            if not device.online or MODEL_COMPLETE not in device.features:
                continue
            models = [item for item in device.features if item.startswith(MODEL_ID_PREFIX)]
            if len(models) == 1:
                (model_id,) = models
                found.append(
                    LocalCandidate(
                        uuid5(device.id, MODEL_COMPLETE),
                        "device-local",
                        partial(complete, device.id, model_id),
                        model_id,
                    )
                )
        return found

    return LocalCompletion(
        candidates, cpu_url=app.state.local_model_url, cpu_model=app.state.local_model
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


async def query_embedding(router: ModelRouter, ctx: TenantContext, text: str) -> Embedding | None:
    """Use text recall when no embedding model answers."""
    with suppress(EmbeddingUnavailable):
        (vector,) = await router.embed(ctx, [text], purpose="query")
        return vector
    return None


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
                    m.reasoning,
                    m.reasoning_model,
                )
                for m in call.messages
            ),
            response_format=call.response_format
            or ("json_object" if call.profile in ("classify", "distill") else "text"),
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
            background=call.background,
            minimum_context_tokens=call.minimum_context_tokens,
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
                        trust=delta.routed.trust,
                        cut_short=response.finish_reason in CUT_SHORT,
                    ),
                )
        except LocalBackgroundUnavailable:
            raise LocalModelUnavailable from None
        except (NoRouteAvailable, ProviderError) as error:
            # The kind of refusal is the only clue an operator gets; bodies are never logged.
            tried = getattr(error, "attempts", ())
            _LOGGER.warning(
                "No model answered for %s: %s %s",
                call.profile,
                type(error).__name__,
                ", ".join(f"{a.model} {a.outcome}" for a in tried),
            )
            passing = (
                error.transient
                if isinstance(error, NoRouteAvailable)
                else error.retryable and not isinstance(error, ProviderAuthError)
            )
            raise ModelUnavailable(transient=passing) from None
        except LimitReached:
            raise UsageLimitHit from None
