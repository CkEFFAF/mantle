"""Owner review of project candidates. Only a browser can read the draft text."""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.principal import Principal
from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.research.candidates import Detail, Review, Summary
from mantle.substrate.conversations_protocol import (
    USER_BLOCKS,
    MessageDraft,
    validate_content,
)
from mantle.substrate.database import DatabaseUnitOfWork
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.research_candidates import PostgresCandidateStore
from mantle.substrate.research_candidates_protocol import (
    Candidate,
    CandidateConflict,
    CandidateDecision,
    CandidateNotFound,
    CandidateStatus,
    InvalidCandidate,
)
from mantle.substrate.tasks import PostgresTaskStore

from ..authentication import BrowserPrincipal, identity_database
from ..supervision import route_job
from .conversations import Stores
from .research import SdkReader
from .research_boards import Scope

router = APIRouter(
    prefix="/v1/research",
    tags=["research"],
    responses={status: {"model": ErrorEnvelope} for status in (401, 403, 404, 409, 422)},
)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    scope: str = Field(min_length=1, max_length=1024)
    status: CandidateDecision
    version: int = Field(strict=True, ge=1, le=2147483647)


@contextmanager
def _errors(response: Response) -> Iterator[None]:
    response.headers["Cache-Control"] = "private, no-store"
    try:
        yield
    except CandidateNotFound:
        raise MantleError(ErrorCode.NOT_FOUND, "Candidate unavailable", status_code=404) from None
    except CandidateConflict:
        raise MantleError(
            ErrorCode.VERSION_CONFLICT, "Candidate changed", status_code=409
        ) from None
    except InvalidCandidate:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid candidate request", status_code=422
        ) from None


async def candidates(request: Request) -> Review:
    db = await identity_database(request)
    clock: Clock = request.app.state.research_clock
    return Review(PostgresCandidateStore(db, PostgresEventLog(db, clock)), clock)


Service = Annotated[Review, Depends(candidates)]


@router.get("/candidates")
async def list_candidates(
    scope: Scope,
    principal: SdkReader,
    service: Service,
    response: Response,
    status: CandidateStatus | None = None,
) -> list[Summary]:
    with _errors(response):
        return await service.candidates(principal, scope, status)


@router.get("/candidates/{candidate_id}")
async def get_candidate(
    candidate_id: UUID, scope: Scope, principal: SdkReader, service: Service, response: Response
) -> Detail | Summary:
    """Only the owner's browser session receives the untrusted proposal."""
    with _errors(response):
        return await service.get(principal, scope, candidate_id)


@router.post("/candidates/{candidate_id}/decide", openapi_extra={"x-mantle-idempotent": False})
async def review_candidate(
    candidate_id: UUID,
    body: Decision,
    principal: BrowserPrincipal,
    service: Service,
    response: Response,
) -> Summary:
    """Accept a draft or reject it. This never runs or approves a proposed action."""
    with _errors(response):
        return await service.decide(principal, body.scope, candidate_id, body.status, body.version)


class SendBack(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    scope: str = Field(min_length=1, max_length=1024)
    version: int = Field(strict=True, ge=1, le=2147483647)
    note: str = Field(min_length=1, max_length=4000, pattern=r"\S")


@router.post("/candidates/{candidate_id}/return", openapi_extra={"x-mantle-idempotent": False})
async def return_candidate(
    request: Request,
    candidate_id: UUID,
    body: SendBack,
    principal: BrowserPrincipal,
    service: Service,
    stores: Stores,
    response: Response,
) -> Summary:
    """Send a document draft back: the bot gets the owner's words in the chat it was written in,
    as part of the same task, and drafts again. Both happen or neither does."""
    with _errors(response):
        tenant = principal.tenant()
        send = await draft_return(
            stores, service, principal, body.scope, candidate_id, body.version, body.note
        )
        async with stores.database.unit_of_work(tenant) as work:
            summary, _ = await send(work)
        request.app.state.supervision_wake.set()
        return summary


type SendDraft = Callable[[DatabaseUnitOfWork], Awaitable[tuple[Summary, UUID]]]


async def draft_return(
    stores: Stores,
    service: Review,
    principal: Principal,
    scope: str,
    candidate_id: UUID,
    version: int,
    note: str,
) -> SendDraft:
    """Everything is read and checked first. The result sends it within the caller's transaction,
    names the task it belongs to, and the caller wakes the supervisor once that has committed."""
    detail = await service.get(principal, scope, candidate_id)
    if not isinstance(detail, Detail) or detail.status != "pending" or detail.version != version:
        raise CandidateConflict
    tenant = principal.tenant()
    chat = await _written_in(stores, tenant, detail)
    if detail.tool != "research.doc.draft" or chat is None:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED,
            "This proposal cannot be sent back",
            status_code=422,
            details={"reason": "这份草稿所在的对话已经不在了，不能退回。可以不要它，再重新交代。"},
        )
    conversation_id, task_id, native = chat
    name = str(detail.proposal["name"])
    blocks: list[JsonValue] = [
        {
            "type": "text",
            "text": f"退回草稿「{name}」\n\n请按下面的意见修改，改好后重新提交整份草稿：\n\n{note.strip()}",
        }
    ]
    if native:
        # A local agent still has the draft in its session; a model turn starts without it.
        blocks.append(
            {"type": "code", "language": "markdown", "text": str(detail.proposal["text"])}
        )
    content, text = validate_content(blocks, allowed=USER_BLOCKS)
    trust, provenance = principal.content_source()

    async def send(work: DatabaseUnitOfWork) -> tuple[Summary, UUID]:
        now = stores.clock.now()
        summary = await service.decide(
            principal, scope, candidate_id, "rejected", version, work=work
        )
        message = await stores.store.post(
            tenant,
            MessageDraft(
                stores.ids(),
                conversation_id,
                "user",
                tenant.user_id,
                "user",
                content,
                text,
                task_id=task_id,
                trust=trust,
                provenance=provenance,
                via="session",
            ),
            now,
            work=work,
        )
        await stores.jobs.enqueue(
            route_job(tenant, conversation_id, message.id, now), now, work=work
        )
        return summary, task_id

    return send


async def draft_request(stores: Stores, tenant: TenantContext, detail: Detail) -> str:
    """What the bot was asked for when it wrote this draft."""
    tasks = PostgresTaskStore(stores.database, PostgresEventLog(stores.database, stores.clock))
    run = await tasks.get_run(tenant, detail.run_id)
    task = None if run is None else await tasks.get(tenant, run.task_id)
    return "" if task is None else task.description or task.title


async def _written_in(
    stores: Stores, tenant: TenantContext, detail: Detail
) -> tuple[UUID, UUID, bool] | None:
    """The open chat and task a draft came from, and whether a server model wrote it."""
    tasks = PostgresTaskStore(stores.database, PostgresEventLog(stores.database, stores.clock))
    run = await tasks.get_run(tenant, detail.run_id)
    task = None if run is None else await tasks.get(tenant, run.task_id)
    if task is None or task.conversation_id is None:
        return None
    conversation = await stores.store.get(tenant, task.conversation_id)
    bot = await stores.bots.get(tenant, detail.bot_id)
    if (
        conversation is None
        or conversation.archived_at is not None
        or bot is None
        or bot.id not in conversation.bot_ids
    ):
        return None
    return conversation.id, task.id, bot.runtime.get("kind") == "native"


class Apply(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    scope: str = Field(min_length=1, max_length=1024)
    version: int = Field(strict=True, ge=1, le=2147483647)
    save: Literal["new", "update", "copy"] = "new"
    """For a document draft: a new document, a new version of the one it revises, or a new
    document under a free name."""
    seq: int | None = Field(default=None, ge=0)
    """With ``update``: the revision of the document the owner has seen."""


class DraftTarget(BaseModel):
    doc_id: UUID
    code: str
    name: str
    text: str
    seq: int


@router.get("/candidates/{candidate_id}/target")
async def draft_target_route(
    request: Request,
    candidate_id: UUID,
    scope: Scope,
    principal: BrowserPrincipal,
    service: Service,
    response: Response,
) -> DraftTarget | None:
    """The saved document a pending draft would replace, with its text to compare."""
    from .research_apply import draft_target

    with _errors(response):
        detail = await service.get(principal, scope, candidate_id)
        if not isinstance(detail, Detail) or detail.tool != "research.doc.draft":
            raise CandidateNotFound
        if detail.status != "pending":
            return None
        found = await draft_target(request, principal.tenant(), _candidate(detail))
    if found is None:
        return None
    return DraftTarget(
        doc_id=found.id, code=found.code, name=found.name, text=found.text, seq=found.seq
    )


def _candidate(detail: Detail) -> Candidate:
    return Candidate(
        detail.id,
        detail.scope_id,
        detail.bot_id,
        detail.run_id,
        detail.tool,
        dict(detail.proposal),
        detail.created_at,
        detail.status,
        detail.version,
    )


@router.post("/candidates/{candidate_id}/apply", openapi_extra={"x-mantle-idempotent": False})
async def apply_candidate_route(
    request: Request,
    candidate_id: UUID,
    body: Apply,
    principal: BrowserPrincipal,
    service: Service,
    response: Response,
) -> dict[str, Any]:
    """Accept and run (m32 §4.21): the proposed action runs once through the same services people
    use, then the candidate is marked accepted. If it cannot run, it stays pending and 422 says why."""
    from .research_apply import NotApplied, apply_candidate

    with _errors(response):
        detail = await service.get(principal, body.scope, candidate_id)
        if not isinstance(detail, Detail) or detail.status != "pending":
            raise CandidateConflict
        if detail.version != body.version:
            raise CandidateConflict
        try:
            applied = await apply_candidate(
                request, principal.tenant(), _candidate(detail), body.save, body.seq
            )
        except NotApplied as error:
            raise MantleError(
                ErrorCode.VALIDATION_FAILED,
                "The proposal could not be applied",
                status_code=422,
                details={"reason": str(error)},
            ) from None
        summary = await service.decide(
            principal, body.scope, candidate_id, "accepted", body.version
        )
        return {"candidate": summary, "applied": applied}
