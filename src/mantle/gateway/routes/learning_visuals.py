"""Visuals and blackboard lessons over HTTP (m31 §3.2, §4.8; L-07, L-08)."""

from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.learning.visual_checker import CheckerUnavailable, InvalidVisual, Issue
from mantle.learning.visuals import Visuals
from mantle.substrate.database import Database
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict, LearningNotFound
from mantle.substrate.learning_visuals import PostgresVisualStore
from mantle.substrate.learning_visuals_protocol import Lesson, Visual

from ..authentication import BrowserPrincipal, identity_database
from .duties import SendBack, send_back_learning

router = APIRouter(prefix="/v1/learning", tags=["learning"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    409: {"model": ErrorEnvelope, "description": "Already decided or key taken"},
    422: {"model": ErrorEnvelope, "description": "Invalid visual or lesson"},
}
_CHECKED = {
    **_ERRORS,
    503: {"model": ErrorEnvelope, "description": "Visual checker unavailable"},
}
_RW = {"x-mantle-idempotent": False}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VisualReply(_Body):
    id: UUID
    space_id: UUID
    key: str
    title: str
    kind: str
    spec: JsonObject
    explanation: JsonObject
    node_ids: list[UUID]
    origin: str
    executor: str
    status: str
    reject_reason: str
    version: int
    created_at: datetime | None
    replaces: UUID | None = None
    """The approved diagram this candidate is a new version of."""


class SubmissionReply(VisualReply):
    warnings: list[Issue]


class VisualBody(_Body):
    space_id: UUID
    key: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")
    title: str = Field(min_length=1, max_length=80)
    kind: Literal["flow", "lab", "structure", "sequence"]
    spec: JsonObject
    explanation: JsonObject
    node_ids: list[UUID] = Field(default_factory=list, max_length=12)


class DecideBody(_Body):
    version: int = Field(ge=1)
    action: Literal["approve", "reject"]
    reason: str = Field(default="", max_length=300)


class RedoReply(_Body):
    task_id: UUID


class LessonReply(_Body):
    id: UUID
    section_id: UUID
    title: str
    beats: list[JsonValue]
    version: int


class LessonBody(_Body):
    title: str = Field(min_length=1, max_length=80)
    beats: list[JsonValue] = Field(min_length=1, max_length=40)


def _visual(v: Visual) -> VisualReply:
    return VisualReply(
        id=v.id,
        space_id=v.space_id,
        key=v.key,
        title=v.title,
        kind=v.kind,
        spec=v.spec,
        explanation=v.explanation,
        node_ids=list(v.node_ids),
        origin=v.origin,
        executor=v.executor,
        status=v.status,
        reject_reason=v.reject_reason,
        version=v.version,
        created_at=v.created_at,
        replaces=v.replaces,
    )


def _lesson(x: Lesson) -> LessonReply:
    return LessonReply(
        id=x.id, section_id=x.section_id, title=x.title, beats=list(x.beats), version=x.version
    )


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, LearningConflict):
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "Already decided or key taken", status_code=409
        ) from None
    if isinstance(error, CheckerUnavailable):
        raise MantleError(
            ErrorCode.SERVICE_UNAVAILABLE, "Visual checker unavailable", status_code=503
        ) from None
    if isinstance(error, InvalidVisual):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED,
            "Invalid visual",
            status_code=422,
            details={"issues": [asdict(issue) for issue in error.issues]},
        ) from None
    if isinstance(error, InvalidLearning):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_HANDLED = (LearningNotFound, LearningConflict, InvalidLearning)


def build_visuals(database: Database, clock: Clock, ids: IdSource) -> Visuals:
    return Visuals(PostgresVisualStore(database), PostgresLearningStore(database), ids, clock.now)


async def visuals(request: Request) -> Visuals:
    clock: Clock = request.app.state.learning_clock
    return build_visuals(await identity_database(request), clock, request.app.state.learning_ids)


Service = Annotated[Visuals, Depends(visuals)]


@router.get("/visuals", openapi_extra=_RW, responses=_ERRORS)
async def list_visuals(
    response: Response,
    principal: BrowserPrincipal,
    service: Service,
    space: UUID | None = None,
    status: Literal["candidate", "approved", "rejected"] | None = None,
) -> list[VisualReply]:
    response.headers["Cache-Control"] = "no-store"
    return [
        _visual(v) for v in await service.store.visuals(principal.tenant(), space, status=status)
    ]


@router.post("/visuals", status_code=201, openapi_extra=_RW, responses=_CHECKED)
async def create_visual(
    body: VisualBody, principal: BrowserPrincipal, service: Service
) -> SubmissionReply:
    warnings: list[Issue] = []
    try:
        made = await service.propose(
            principal.tenant(),
            body.space_id,
            body.key,
            body.title,
            body.kind,
            body.spec,
            body.explanation,
            node_ids=tuple(body.node_ids),
            origin="user",
            warnings=warnings,
        )
    except _HANDLED as error:
        _fail(error)
    return SubmissionReply(**_visual(made).model_dump(), warnings=warnings)


@router.post("/visuals/{visual_id}/decide", openapi_extra=_RW, responses=_CHECKED)
async def decide_visual(
    visual_id: UUID, body: DecideBody, principal: BrowserPrincipal, service: Service
) -> VisualReply:
    try:
        return _visual(
            await service.decide(
                principal.tenant(), visual_id, body.action, body.reason, body.version
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.post(
    "/visuals/{visual_id}/return",
    status_code=201,
    openapi_extra=_RW,
    responses={**_ERRORS, 429: {"model": ErrorEnvelope, "description": "Too many redos"}},
)
async def return_visual(
    visual_id: UUID, body: SendBack, request: Request, principal: BrowserPrincipal
) -> RedoReply:
    """Send a diagram back with the owner's words; the illustrator hands in a new version."""
    return RedoReply(
        task_id=await send_back_learning(request, principal.tenant(), "visual", visual_id, body)
    )


@router.get("/sections/{section_id}/lessons", openapi_extra=_RW, responses=_ERRORS)
async def list_lessons(
    section_id: UUID, response: Response, principal: BrowserPrincipal, service: Service
) -> list[LessonReply]:
    response.headers["Cache-Control"] = "no-store"
    try:
        return [_lesson(x) for x in await service.store.lessons(principal.tenant(), section_id)]
    except _HANDLED as error:
        _fail(error)


@router.post(
    "/sections/{section_id}/lessons", status_code=201, openapi_extra=_RW, responses=_ERRORS
)
async def create_lesson(
    section_id: UUID, body: LessonBody, principal: BrowserPrincipal, service: Service
) -> LessonReply:
    try:
        return _lesson(
            await service.save_lesson(principal.tenant(), section_id, body.title, body.beats)
        )
    except _HANDLED as error:
        _fail(error)


@router.delete("/lessons/{lesson_id}", status_code=204, openapi_extra=_RW, responses=_ERRORS)
async def delete_lesson(lesson_id: UUID, principal: BrowserPrincipal, service: Service) -> Response:
    try:
        await service.store.delete_lesson(principal.tenant(), lesson_id)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


def visual_writer(database: Database, clock: Clock, ids: IdSource):  # type: ignore[no-untyped-def]
    """The callable behind ``learning.visual.write``: candidates only, the user approves."""
    service = build_visuals(database, clock, ids)

    async def write(ctx: TenantContext, args: JsonObject, author: str) -> str:
        try:
            spec = args.get("spec")
            explanation = args.get("explanation")
            if not isinstance(spec, dict) or not isinstance(explanation, dict):
                raise InvalidLearning("spec")
            made = await service.propose(
                ctx,
                UUID(str(args.get("space_id"))),
                str(args.get("key", "")),
                str(args.get("title", "")),
                str(args.get("kind", "flow")),  # type: ignore[arg-type]
                spec,
                explanation,
                node_ids=tuple(UUID(str(n)) for n in (args.get("node_ids") or [])),  # type: ignore[union-attr]
                executor=author,
            )
        except ValueError:
            raise InvalidLearning("visual") from None
        return f"图解「{made.title}」已放进图形库候选，等用户批准。"

    return write
