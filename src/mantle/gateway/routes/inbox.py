"""Read, defer and acknowledge private notifications. Actions keep their own authorization."""

from datetime import datetime, timedelta
from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal
from mantle.core.protocol import Clock
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.inbox import PostgresInboxStore
from mantle.substrate.inbox_protocol import (
    Change,
    Cursor,
    InboxStore,
    MissingNotice,
    Notice,
    NoticeTask,
    Preferences,
    StaleSettings,
    View,
)
from mantle.substrate.memory_writer_protocol import MemoryQuestion
from mantle.substrate.protocol import UnitOfWork

from ..authentication import BrowserPrincipal, identity_database, require_grant
from ..device_work import ApprovalReply, approval_reply
from ..idempotency import IdempotentRequest, WriteResponse
from ..memory_writes import memory_writer_store
from .conversations import MessageReply, message_reply

router = APIRouter(prefix="/v1", tags=["inbox"])
_READ = {"x-mantle-idempotent": False}
_WRITE = {"x-mantle-idempotent": True}
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Missing grant or CSRF verification"},
    404: {"model": ErrorEnvelope, "description": "Unavailable notification or action"},
    409: {"model": ErrorEnvelope, "description": "Settings changed"},
    422: {"model": ErrorEnvelope, "description": "Invalid notification request"},
    503: {"model": ErrorEnvelope, "description": "Inbox unavailable"},
}


class NotificationPage(BaseModel):
    items: list[Notice]
    unread_count: int
    next_cursor: str | None = None


class ReadNotices(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[UUID] = Field(min_length=1, max_length=100)


class UpdateNotice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Change
    snoozed_until: AwareDatetime | None = None


class NotificationAction(BaseModel):
    approval: ApprovalReply | None = None
    question: MessageReply | None = None
    memory: MemoryQuestion | None = None


def _missing() -> NoReturn:
    raise MantleError(ErrorCode.NOT_FOUND, "Notification unavailable", status_code=404) from None


def _invalid() -> NoReturn:
    raise MantleError(
        ErrorCode.VALIDATION_FAILED, "Invalid notification request", status_code=422
    ) from None


async def _store(request: Request) -> InboxStore:
    db = await identity_database(request)
    return PostgresInboxStore(db, PostgresEventLog(db, request.app.state.inbox_clock))


Reader = Annotated[Principal, Depends(require_grant(GrantOperation.NOTIFICATIONS_READ))]
Store = Annotated[InboxStore, Depends(_store)]


def _now(request: Request) -> datetime:
    clock: Clock = request.app.state.inbox_clock
    return clock.now()


def _decode(value: str | None) -> Cursor | None:
    if value is None:
        return None
    try:
        iso, marker, key = value.partition("|")
        at = datetime.fromisoformat(iso)
        if not marker or at.utcoffset() is None:
            _invalid()
        return at, UUID(key)
    except (ValueError, OverflowError):
        _invalid()


@router.get("/notifications", openapi_extra=_READ, responses=_ERRORS)
async def list_notifications(
    request: Request,
    response: Response,
    principal: Reader,
    store: Store,
    view: View = "inbox",
    cursor: Annotated[str | None, Query(max_length=96)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
) -> NotificationPage:
    response.headers["Cache-Control"] = "private, no-store"
    items, count = await store.page(
        principal.tenant(), view, _now(request), before=_decode(cursor), limit=limit + 1
    )
    after = None
    if len(items) > limit:
        last = items[limit - 1]
        after = f"{last.updated_at.isoformat()}|{last.id}"
    return NotificationPage(items=items[:limit], unread_count=count, next_cursor=after)


@router.get("/notifications/tasks", openapi_extra=_READ, responses=_ERRORS)
async def notification_tasks(
    request: Request, response: Response, principal: BrowserPrincipal, store: Store
) -> list[NoticeTask]:
    """What the unread task notices are about. Browser sessions only: it quotes the bot."""
    response.headers["Cache-Control"] = "private, no-store"
    return await store.tasks(principal.tenant(), _now(request))


async def _change(
    request: Request,
    principal: Principal,
    store: InboxStore,
    idem: IdempotentRequest,
    ids: list[UUID],
    data: UpdateNotice,
) -> Response:
    ctx = principal.tenant()

    async def save(work: UnitOfWork | None) -> WriteResponse:
        now = _now(request)
        until = data.snoozed_until
        if (data.action == "snooze") != (until is not None) or (
            until is not None and not now < until <= now + timedelta(days=365)
        ):
            _invalid()
        try:
            await store.change(ctx, ids, data.action, now, until, work=work)
        except MissingNotice:
            _missing()
        return WriteResponse(204, None)

    return await idem.execute(
        ctx, {"ids": [str(key) for key in ids], "change": data.model_dump(mode="json")}, save
    )


@router.post("/notifications/read", openapi_extra=_WRITE, responses=_ERRORS, status_code=204)
async def read_notifications(
    body: ReadNotices, request: Request, principal: Reader, store: Store, idem: IdempotentRequest
) -> Response:
    return await _change(request, principal, store, idem, body.ids, UpdateNotice(action="read"))


@router.patch(
    "/notifications/{notification_id}", openapi_extra=_WRITE, responses=_ERRORS, status_code=204
)
async def update_notification(
    notification_id: UUID,
    body: UpdateNotice,
    request: Request,
    principal: Reader,
    store: Store,
    idem: IdempotentRequest,
) -> Response:
    return await _change(request, principal, store, idem, [notification_id], body)


@router.get("/notifications/{notification_id}/action", openapi_extra=_READ, responses=_ERRORS)
async def notification_action(
    notification_id: UUID,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    store: Store,
) -> NotificationAction:
    """Never put message bodies, device details or memory content into the feed or PAT responses."""
    response.headers["Cache-Control"] = "private, no-store"
    ctx = principal.tenant()
    try:
        row = await store.get(ctx, notification_id)
    except MissingNotice:
        _missing()
    db = await identity_database(request)
    src = row.source
    if row.kind == "approval.requested" and src.approval_id:
        approval = await PostgresDeviceAccessStore(db).get(ctx, src.approval_id)
        if approval and approval.status == "pending" and approval.bot_id == src.bot_id:
            return NotificationAction(approval=approval_reply(approval))
    elif row.kind == "message.question" and src.message_id:
        chats = PostgresConversationStore(db, PostgresEventLog(db, request.app.state.inbox_clock))
        message = await chats.get_message(ctx, src.message_id)
        if (
            message
            and message.conversation_id == src.conversation_id
            and message.status == "complete"
            and message.author_kind == "bot"
            and message.reply_to is not None
            and message.author_id == src.bot_id
            and message.provenance.get("routing") == "ask"
            and message.content
            and message.content[0].get("type") == "choice"
            and not message.content[0].get("answered")
        ):
            conversation = await chats.get(ctx, message.conversation_id)
            original = await chats.get_message(ctx, message.reply_to)
            if (
                original
                and original.author_kind == "user"
                and original.status == "complete"
                and original.conversation_id == message.conversation_id
                and conversation
                and not conversation.archived_at
                and message.author_id in conversation.bot_ids
            ):
                return NotificationAction(question=message_reply(message))
    elif (
        row.kind == "memory.question"
        and src.question_id
        and request.app.state.local_background_models
    ):
        questions = await memory_writer_store(request.app, db).questions(
            ctx, _now(request), 1, question_id=src.question_id
        )
        if questions and questions[0].message_id:
            chats = PostgresConversationStore(
                db, PostgresEventLog(db, request.app.state.inbox_clock)
            )
            card = await chats.get_message(ctx, questions[0].message_id)
            if (
                card
                and card.status == "complete"
                and card.provenance.get("memory_question") == str(src.question_id)
            ):
                return NotificationAction(memory=questions[0])
    _missing()


@router.get("/notification-settings", openapi_extra=_READ, responses=_ERRORS)
async def get_notification_settings(
    response: Response, principal: BrowserPrincipal, store: Store
) -> Preferences:
    response.headers["Cache-Control"] = "private, no-store"
    return await store.preferences(principal.tenant())


@router.put(
    "/notification-settings", openapi_extra=_WRITE, responses=_ERRORS, response_model=Preferences
)
async def set_notification_settings(
    body: Preferences, principal: BrowserPrincipal, store: Store, idem: IdempotentRequest
) -> Response:
    ctx = principal.tenant()

    async def save(work: UnitOfWork | None) -> WriteResponse:
        try:
            result = await store.save(ctx, body, work=work)
        except StaleSettings:
            raise MantleError(
                ErrorCode.VERSION_CONFLICT, "Notification settings changed", status_code=409
            ) from None
        return WriteResponse(200, result.model_dump(mode="json"))

    return await idem.execute(ctx, body.model_dump(mode="json"), save)


def install(app: FastAPI, *, clock: Clock) -> None:
    app.state.inbox_clock = clock
    app.include_router(router)
