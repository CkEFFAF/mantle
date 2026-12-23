"""Preview the scoped context a bot can see."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.context.protocol import CompiledContext, ContextBudgetExceeded, KnowledgeBoundary
from mantle.context.service import ContextCompiler, TokenEstimator
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock
from mantle.runtime.agent import workspace_profile
from mantle.substrate.bots import PostgresBotStore, PostgresTemplateStore
from mantle.substrate.bots_protocol import TemplateNotFound
from mantle.substrate.context_protocol import ContextTrace
from mantle.substrate.context_source import PostgresContextSource
from mantle.substrate.context_traces import PostgresContextTraceStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import MAX_TEXT
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.records import PostgresRecordStore
from mantle.substrate.refs import PostgresRefStore
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.workspaces import PostgresWorkspaceStore

from ..authentication import BrowserPrincipal, identity_database
from ..context_compilation import (
    CONTEXT_OUTPUT_TOKENS,
    ContextCompilation,
    bot_instructions,
    tool_token_cost,
)
from ..model_router import process_router, query_embedding
from ..supervision import context_tool_definitions

router = APIRouter(tags=["context"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "A browser session is required"},
    403: {"model": ErrorEnvelope, "description": "Session or CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Bot or conversation unavailable"},
    422: {"model": ErrorEnvelope, "description": "Invalid context or budget exceeded"},
    503: {"model": ErrorEnvelope, "description": "Context storage unavailable"},
}


class PreviewContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bot_id: UUID
    query: Annotated[str, Field(min_length=1, max_length=MAX_TEXT)]
    conversation_id: UUID | None = None


@router.post("/v1/context/preview", openapi_extra={"x-mantle-idempotent": False}, responses=_ERRORS)
async def preview_context(
    request: Request, response: Response, body: PreviewContext, principal: BrowserPrincipal
) -> CompiledContext:
    if not body.query.strip():
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "A context query is required", status_code=422
        )
    ctx = principal.tenant()
    database = await identity_database(request)
    clock: Clock = request.app.state.conversation_clock
    events = PostgresEventLog(database, clock)
    bot = await PostgresBotStore(database, events).get(ctx, body.bot_id)
    if bot is None:
        raise MantleError(ErrorCode.NOT_FOUND, "Bot unavailable", status_code=404)
    boundary = KnowledgeBoundary(ctx.user_id, bot.scope_id, tuple(bot.projects))
    conversations = PostgresConversationStore(database, events)
    conversation = None
    if body.conversation_id is not None:
        conversation = await conversations.get(ctx, body.conversation_id)
        if conversation is None or not boundary.proximity(conversation.scope_id):
            raise MantleError(ErrorCode.NOT_FOUND, "Conversation unavailable", status_code=404)
    template_id, _, version = bot.role.partition("@")
    try:
        role = await PostgresTemplateStore(database).template(template_id, int(version))
        role_instructions = role.instructions
    except (ValueError, TemplateNotFound):
        role_instructions = ""
    instructions = bot_instructions(bot, role_instructions)
    compilation = ContextCompilation(
        source=PostgresContextSource(database),
        conversations=conversations,
        memory=PostgresMemoryStore(database, events),
        refs=PostgresRefStore(database, events),
        records=PostgresRecordStore(database, events),
        scopes=PostgresScopeStore(database, events),
        workspaces=PostgresWorkspaceStore(database),
        learning=PostgresLearningStore(database),
        clock=clock,
    )
    model_router = process_router(request.app, database)
    tools = await context_tool_definitions(request.app, database, ctx, bot)
    routing_profile = await workspace_profile(
        ctx, bot, conversation.scope_id if conversation else None, PostgresWorkspaceStore(database)
    )
    windows, bytes_per_token = await model_router.context_budget(
        ctx, bot.model_profiles, tools=bool(tools), profile=routing_profile
    )
    estimator = TokenEstimator(bytes_per_token)
    embedding = (
        None
        if request.app.state.embedding_model is None
        else await query_embedding(model_router, ctx, body.query[:2000])
    )
    prepared = await compilation.prepare(
        ctx,
        bot,
        query=body.query,
        instructions=instructions,
        conversation=conversation,
        window_tokens=windows[-1],
        output_tokens=CONTEXT_OUTPUT_TOKENS,
        tool_tokens=tool_token_cost(estimator, tools),
        embedding=embedding,
        include_learning=any(t.name == "learning.explain_from_known" for t in tools),
    )
    try:
        result, _ = ContextCompiler(estimator).fit(prepared, windows)
    except ContextBudgetExceeded:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED,
            "The query exceeds the context preview budget",
            status_code=422,
        ) from None
    response.headers["Cache-Control"] = "no-store"
    return result


@router.get(
    "/v1/runs/{run_id}/context", openapi_extra={"x-mantle-idempotent": False}, responses=_ERRORS
)
async def run_context(
    run_id: UUID, request: Request, response: Response, principal: BrowserPrincipal
) -> ContextTrace:
    database = await identity_database(request)
    clock: Clock = request.app.state.conversation_clock
    trace = await PostgresContextTraceStore(database).get(principal.tenant(), run_id, clock.now())
    if trace is None:
        raise MantleError(ErrorCode.NOT_FOUND, "Context trace unavailable", status_code=404)
    response.headers["Cache-Control"] = "no-store"
    return trace


def install(app: FastAPI) -> None:
    app.include_router(router)
