"""Owner-scoped automation and the one unauthenticated, secret-bearing hook."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import BaseModel, ConfigDict, JsonValue, SecretStr
from starlette.types import ASGIApp, Receive, Scope, Send

from mantle.auth.principal import background_principal
from mantle.automation.models import TriggerChanges, TriggerDefinition, TriggerSpec, TriggerTemplate
from mantle.automation.service import TriggerEngine, authenticate_hook
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.event_types import EVENT_SCHEMAS
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.trigger_work import hook_identity
from mantle.substrate.triggers import PostgresTriggerStore
from mantle.substrate.triggers_protocol import (
    HookLimited,
    Outcome,
    TriggerConflict,
    TriggerKind,
    TriggerMissing,
)
from mantle.substrate.workspaces import PostgresWorkspaceStore

from ..authentication import BrowserPrincipal, RecentPrincipal, identity_database
from ..idempotency import IdempotentRequest, WriteResponse

router = APIRouter(
    tags=["triggers"],
    responses={status: {"model": ErrorEnvelope} for status in (401, 403, 404, 409, 422, 429, 503)},
)
_READ = {"x-mantle-idempotent": False}
_WRITE = {"x-mantle-step-up": True, "x-mantle-idempotent": False}
_IDEMPOTENT = {**_WRITE, "x-mantle-idempotent": True}


class TriggerReply(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    bot_id: UUID
    kind: TriggerKind
    name: str
    spec: dict[str, JsonValue]
    task_template: TriggerTemplate
    enabled: bool
    version: int
    fire_count: int
    failure_streak: int
    last_fired_at: datetime | None
    last_result: Outcome | None
    next_fire_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CreatedReply(TriggerReply):
    webhook_secret: str | None = None
    secret_shown: bool = False


class FireReply(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    trigger_id: UUID
    fired_at: datetime
    task_id: UUID | None
    outcome: Outcome


async def _engine(request: Request) -> TriggerEngine:
    state = request.app.state
    db = await identity_database(request)
    events = PostgresEventLog(db, state.task_clock)
    return TriggerEngine(
        PostgresTriggerStore(db, events),
        PostgresTaskStore(db, events),
        PostgresBotStore(db, events),
        state.task_clock,
        state.task_ids,
        keys=state.secrets.token_hmac_key,
        workspaces=PostgresWorkspaceStore(db),
    )


Engine = Annotated[TriggerEngine, Depends(_engine)]


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except TriggerMissing:
        raise MantleError(ErrorCode.NOT_FOUND, "Trigger unavailable", status_code=404) from None
    except TriggerConflict:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "Trigger changed or disabled", status_code=409
        ) from None
    except HookLimited:
        raise MantleError(ErrorCode.RATE_LIMITED, "Too many deliveries", status_code=429) from None
    except (ValueError, RecursionError):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid trigger or payload", status_code=422
        ) from None


def _validate(spec: TriggerSpec | None) -> None:
    if spec and spec.event_type and spec.event_type not in EVENT_SCHEMAS:
        raise ValueError("Unknown event type")


async def _chat(
    request: Request, ctx: TenantContext, bot_id: UUID, template: TriggerTemplate | None
) -> None:
    """A trigger may answer in a chat only if that chat is the owner's and the bot is in it."""
    if template is None or template.conversation_id is None:
        return
    db = await identity_database(request)
    found = await PostgresConversationStore(
        db, PostgresEventLog(db, request.app.state.task_clock)
    ).get(ctx, template.conversation_id)
    if found is None or found.archived_at is not None or bot_id not in found.bot_ids:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "The bot is not in that chat", status_code=422
        )


@router.get("/v1/triggers", openapi_extra=_READ)
async def list_triggers(
    principal: BrowserPrincipal,
    engine: Engine,
    bot_id: UUID | None = None,
    after: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[TriggerReply]:
    items = await engine.store.list_triggers(
        principal.tenant(), bot=bot_id, after=after, limit=limit
    )
    return [TriggerReply.model_validate(item) for item in items]


@router.post(
    "/v1/triggers", status_code=201, response_model=CreatedReply, openapi_extra=_IDEMPOTENT
)
async def create_trigger(
    body: TriggerDefinition,
    request: Request,
    principal: RecentPrincipal,
    engine: Engine,
    idem: IdempotentRequest,
) -> Response:
    ctx = principal.tenant()
    await _chat(request, ctx, body.bot_id, body.task_template)

    async def write(work: UnitOfWork | None) -> WriteResponse:
        with _errors():
            _validate(body.spec)
            item, secret = await engine.create(ctx, body, work=work)
            reply = TriggerReply.model_validate(item).model_dump(mode="json")
            if secret:
                reply["webhook_secret"] = secret
            return WriteResponse(201, reply)

    response = await idem.execute(
        ctx,
        body.model_dump(mode="json", exclude_unset=True),
        write,
        secret_fields=frozenset({"webhook_secret"}),
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/v1/triggers/{trigger_id}", openapi_extra=_READ)
async def get_trigger(
    trigger_id: UUID, principal: BrowserPrincipal, engine: Engine
) -> TriggerReply:
    with _errors():
        return TriggerReply.model_validate(await engine.fetch(principal.tenant(), trigger_id))


@router.patch("/v1/triggers/{trigger_id}", openapi_extra=_WRITE)
async def update_trigger(
    trigger_id: UUID,
    body: TriggerChanges,
    request: Request,
    principal: RecentPrincipal,
    engine: Engine,
) -> TriggerReply:
    if body.task_template is not None and body.task_template.conversation_id is not None:
        with _errors():
            current = await engine.fetch(principal.tenant(), trigger_id)
        await _chat(request, principal.tenant(), current.bot_id, body.task_template)
    with _errors():
        _validate(body.spec)
        return TriggerReply.model_validate(
            await engine.change(principal.tenant(), trigger_id, body)
        )


@router.delete("/v1/triggers/{trigger_id}", status_code=204, openapi_extra=_WRITE)
async def delete_trigger(
    trigger_id: UUID,
    version: Annotated[int, Query(ge=1)],
    principal: RecentPrincipal,
    engine: Engine,
) -> Response:
    with _errors():
        await engine.change(
            principal.tenant(), trigger_id, TriggerChanges(version=version), delete=True
        )
    return Response(status_code=204)


@router.get("/v1/triggers/{trigger_id}/fires", openapi_extra=_READ)
async def list_fires(
    trigger_id: UUID,
    principal: BrowserPrincipal,
    engine: Engine,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[FireReply]:
    ctx = principal.tenant()
    with _errors():
        await engine.fetch(ctx, trigger_id)
        return [
            FireReply.model_validate(item)
            for item in await engine.store.history(ctx, trigger_id, limit)
        ]


@router.post(
    "/v1/triggers/{trigger_id}/fire",
    status_code=201,
    response_model=FireReply,
    openapi_extra=_IDEMPOTENT,
)
async def fire_trigger(
    trigger_id: UUID,
    request: Request,
    principal: RecentPrincipal,
    engine: Engine,
    idem: IdempotentRequest,
) -> Response:
    ctx = principal.tenant()

    async def write(work: UnitOfWork | None) -> WriteResponse:
        with _errors():
            item = await engine.fire(ctx, trigger_id, engine.ids(), work=work)
            return WriteResponse(201, FireReply.model_validate(item).model_dump(mode="json"))

    response = await idem.execute(ctx, None, write)
    request.app.state.supervision_run_wake.set()
    return response


class HideHookSecret:
    """Keep bearer material out of ASGI path parameters, redirects and request logs."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith("/v1/hooks/"):
            prefix, sep, secret = scope["path"][len("/v1/hooks/") :].partition("/")
            if sep:
                scope["mantle.hook"] = SecretStr(secret)
                path = f"/v1/hooks/{prefix}/hidden"
                scope["path"] = path
                scope["raw_path"] = path.encode()
        await self.app(scope, receive, send)


async def _payload(request: Request) -> JsonObject:
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 16384:
            raise ValueError("Oversized hook")
        body.extend(chunk)
    data = json.loads(body.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Expected an object")
    # Reject non-finite numbers, invalid Unicode and deeply nested values before storage.
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
    if b"\\u0000" in encoded:
        raise ValueError("Invalid hook payload")
    return data


@router.post("/v1/hooks/{trigger_id}/{secret}", status_code=202, openapi_extra=_READ)
async def receive_webhook(
    trigger_id: UUID, secret: str, request: Request, engine: Engine
) -> dict[str, bool]:
    with _errors():
        value: SecretStr = request.scope["mantle.hook"]
        supplied = value.get_secret_value()
        found = await hook_identity(await identity_database(request), trigger_id)
        if (
            len(supplied) > 128
            or not engine.keys
            or not authenticate_hook(engine.keys, trigger_id, supplied, found[1] if found else None)
            or not found
        ):
            raise TriggerMissing
        data = await _payload(request)
        token = request.headers.get("idempotency-key") or str(engine.ids())
        await engine.webhook(
            background_principal(found[0]).tenant(), trigger_id, supplied, data, token
        )
    request.app.state.supervision_run_wake.set()
    return {"accepted": True}


def install(app: FastAPI) -> None:
    app.add_middleware(HideHookSecret)
    app.include_router(router)
