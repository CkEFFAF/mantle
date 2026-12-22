"""Questions about a book passage, asked in a quick thread with the chosen bot (L-06, 0007 §4.2)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from mantle.auth.throttle import AttemptLimits
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import JsonObject
from mantle.learning.inquiry import Inquiry, ResponderUnavailable, question_text
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import ConversationDraft, ConversationNotFound
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_content import PostgresContentStore
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict, LearningNotFound
from mantle.substrate.learning_visuals import PostgresVisualStore
from mantle.substrate.workspaces import PostgresWorkspaceStore

from ..authentication import BrowserPrincipal, identity_database
from .daily_tasks import hand_to_bot, wake_task_dispatch

router = APIRouter(prefix="/v1/learning", tags=["learning"])
type Question = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=2400, pattern=r"^[^\x00]+$"),
]
type Text = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=2000, pattern=r"^[^\x00]+$"),
]


class AskBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bot_id: UUID
    book_id: UUID
    expected_revision: int = Field(strict=True, ge=1, le=2147483647)
    anchor: JsonObject
    question: Question


class AskReply(BaseModel):
    bot_id: UUID
    conversation_id: UUID
    message_id: UUID
    source_title: str
    source_quote: str


@router.post(
    "/ask",
    openapi_extra={"x-mantle-idempotent": False},
    responses={code: {"model": ErrorEnvelope} for code in (401, 403, 404, 409, 422, 429)},
)
async def ask(
    body: AskBody,
    principal: BrowserPrincipal,
    request: Request,
    response: Response,
) -> AskReply:
    response.headers["Cache-Control"] = "no-store"
    db = await identity_database(request)
    ctx = principal.tenant()
    state = request.app.state
    clock = state.learning_clock
    limits = AttemptLimits(
        PostgresAuthStore(db),
        state.secrets.token_hmac_key,
        family="learning-ask",
        message="Question limit reached",
    )
    await limits.check("user", ctx.user_id.bytes, clock.now(), minutes=1, limit=30)

    service = Inquiry(
        PostgresContentStore(db),
        PostgresLearningStore(db),
        PostgresVisualStore(db),
        PostgresBotStore(db, PostgresEventLog(db, clock)),
        PostgresWorkspaceStore(db),
    )
    try:
        bot, passage = await service.prepare(
            ctx, body.book_id, body.bot_id, body.anchor, body.expected_revision
        )
    except LearningNotFound:
        raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None
    except InvalidLearning:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid selection", status_code=422
        ) from None
    except (LearningConflict, ResponderUnavailable):
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "Selection or responder changed", status_code=409
        ) from None
    # 0007 §4.2: a quick thread with this bot, hidden from chat lists, kept only if asked.
    hub = f"user:{ctx.user_id}/domain:learning/project:hub"
    scope = hub if hub in bot.projects else f"user:{ctx.user_id}"
    conversations = PostgresConversationStore(db, PostgresEventLog(db, clock))
    message, brief = question_text(passage, body.question)
    try:
        async with db.unit_of_work(ctx) as work:
            thread = await conversations.create(
                ctx,
                ConversationDraft(
                    state.learning_ids(), "quick", scope, "问一句：" + body.question[:60], (bot.id,)
                ),
                clock.now(),
                work=work,
            )
            message_id, _ = await hand_to_bot(
                request,
                ctx,
                bot_id=bot.id,
                conversation_id=thread.id,
                text=message,
                title=("问一句：" + body.question)[:200],
                brief=brief,
                source="learning.ask",
                work=work,
            )
    except ConversationNotFound:
        raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None
    wake_task_dispatch(request)
    return AskReply(
        bot_id=bot.id,
        conversation_id=thread.id,
        message_id=message_id,
        source_title=passage.source_title,
        source_quote=passage.source_quote,
    )
