"""Learning exams over HTTP (m31 §3.2, §4.12; L-11). Answers leave the server only with grades."""

from datetime import datetime
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.learning.exams import Exams, public_body
from mantle.learning.practice import Practice
from mantle.substrate.database import Database
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_content import PostgresContentStore
from mantle.substrate.learning_exam import PostgresExamStore
from mantle.substrate.learning_exam_protocol import Attempt, ExamSession, Question
from mantle.substrate.learning_practice import PostgresPracticeStore
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict, LearningNotFound

from ..authentication import BrowserPrincipal, identity_database
from .duties import SendBack, coach_task, send_back_learning

router = APIRouter(prefix="/v1/learning", tags=["learning"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    409: {
        "model": ErrorEnvelope,
        "description": "Exam state changed, time expired, already answered, or hints not allowed",
    },
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
}
_READ = {"x-mantle-idempotent": False}
_WRITE = {"x-mantle-idempotent": False}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RedoReply(_Body):
    task_id: UUID


class QuestionReply(_Body):
    id: UUID
    book_id: UUID
    chapter_idx: int
    node_id: UUID | None
    type: str
    body: JsonObject
    status: str
    version: int
    hint_count: int
    answer: JsonValue | None = None
    """Only in unapproved drafts, never in a running exam."""
    explain: str | None = None
    hints: list[str] | None = None


class QuestionBody(_Body):
    book_id: UUID
    chapter_idx: int = Field(ge=-1, le=49)
    node_id: UUID | None = None
    type: Literal[
        "hot", "blank", "order", "match", "grid", "tf", "single", "multi", "crash", "short", "case"
    ]
    body: JsonObject
    answer: JsonValue = None
    hints: list[str] = Field(default_factory=list, max_length=3)
    explain: str = Field(default="", max_length=800)


class StatusBody(_Body):
    version: int = Field(ge=1, le=2147483647, strict=True)
    approved: bool


class StartBody(_Body):
    kind: Literal["chapter", "comprehensive", "retry", "periodic"]
    book_id: UUID | None = None
    chapter_idx: int | None = Field(default=None, ge=0, le=49)
    count: int = Field(default=8, ge=4, le=16)
    allow_hints: bool = True
    timed: bool = Field(default=False, strict=True)
    retry_of: UUID | None = None
    preferred_types: list[str] = Field(default_factory=list, max_length=11)


class ProgressReply(_Body):
    question_id: UUID
    sub_idx: int
    tries: int
    hints_used: int
    final: bool
    score: float
    # The learning coach's grading of a short answer: points with quotes and feedback.
    review: JsonObject | None = None


class SessionReply(_Body):
    id: UUID
    kind: str
    book_id: UUID | None
    state: str
    config: JsonObject
    score: float | None
    report: JsonObject | None
    started_at: datetime | None
    finished_at: datetime | None
    remaining_seconds: int | None
    version: int
    question_count: int
    progress: list[ProgressReply] = Field(default_factory=list)
    questions: list[QuestionReply] = Field(default_factory=list)


class HintBody(_Body):
    question_id: UUID
    sub_idx: int = Field(default=0, ge=0, le=3, strict=True)
    expected_tries: int | None = Field(default=None, ge=0, le=2, strict=True)
    expected_hints_used: int | None = Field(default=None, ge=0, le=3, strict=True)


class AnswerBody(HintBody):
    response: JsonValue = None
    give_up: bool = Field(default=False, strict=True)


class ResultReply(_Body):
    part: float
    score: float
    correct: bool
    final: bool
    feedback: str
    hints_used: int
    reveal: JsonObject | None
    # The learning coach grades short answers after the keyword pass (0009 LS-3-3).
    review_task_id: UUID | None = None


class HintReply(_Body):
    hint: str
    hints_used: int


class FinishBody(_Body):
    version: int = Field(ge=1, le=2147483647, strict=True)


def _question(q: Question, *, with_answer: bool) -> QuestionReply:
    return QuestionReply(
        id=q.id,
        book_id=q.book_id,
        chapter_idx=q.chapter_idx,
        node_id=q.node_id,
        type=q.type,
        body=public_body(q) if not with_answer else dict(q.body),
        status=q.status,
        version=q.version,
        hint_count=len(q.hints),
        answer=q.answer if with_answer else None,
        explain=q.explain if with_answer else None,
        hints=list(q.hints) if with_answer else None,
    )


def _session(
    s: ExamSession,
    questions: list[Question] | None = None,
    attempts: list[Attempt] | None = None,
    *,
    now: datetime,
) -> SessionReply:
    by_slot = {(a.question_id, a.sub_idx): a for a in attempts or []}
    remaining = s.remaining_seconds(now)
    progress = []
    for question in questions or []:
        for index in range(question.parts):
            attempt = by_slot.get((question.id, index))
            progress.append(
                ProgressReply(
                    question_id=question.id,
                    sub_idx=index,
                    tries=attempt.submitted if attempt else 0,
                    hints_used=attempt.hints_used if attempt else 0,
                    final=attempt.final if attempt else False,
                    score=attempt.score if attempt and (attempt.final or remaining != 0) else 0.0,
                    review=attempt.review if attempt else None,
                )
            )
    return SessionReply(
        id=s.id,
        kind=s.kind,
        book_id=s.book_id,
        state=s.state,
        config=s.config,
        score=s.score,
        report=s.report,
        started_at=s.started_at,
        finished_at=s.finished_at,
        remaining_seconds=remaining,
        version=s.version,
        question_count=len(s.question_ids),
        progress=progress,
        questions=[_question(q, with_answer=False) for q in questions or []],
    )


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, LearningConflict):
        raise MantleError(
            ErrorCode.STATE_CONFLICT,
            "Exam state changed, time expired, already answered, or hints not allowed",
            status_code=409,
        ) from None
    if isinstance(error, InvalidLearning):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_HANDLED = (LearningNotFound, LearningConflict, InvalidLearning)


def build_exams(database: Database, clock: Clock, ids: IdSource) -> Exams:
    web = PostgresLearningStore(database)
    practice = Practice(PostgresPracticeStore(database), web, ids, clock.now)
    return Exams(
        PostgresExamStore(database), PostgresContentStore(database), practice, ids, clock.now
    )


async def exams(request: Request) -> Exams:
    clock: Clock = request.app.state.learning_clock
    return build_exams(await identity_database(request), clock, request.app.state.learning_ids)


Service = Annotated[Exams, Depends(exams)]


@router.get("/questions", openapi_extra=_READ, responses=_ERRORS)
async def list_questions(
    response: Response,
    principal: BrowserPrincipal,
    service: Service,
    book: UUID,
    status: Literal["draft", "approved", "retired"] = "approved",
) -> list[QuestionReply]:
    response.headers["Cache-Control"] = "no-store"
    try:
        found = await service.store.questions(principal.tenant(), book, statuses=(status,))
    except _HANDLED as error:
        _fail(error)
    return [_question(q, with_answer=status == "draft") for q in found]


@router.post("/questions", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def create_question(
    body: QuestionBody, principal: BrowserPrincipal, service: Service, response: Response
) -> QuestionReply:
    response.headers["Cache-Control"] = "no-store"
    try:
        made = await service.add_question(
            principal.tenant(),
            body.book_id,
            body.chapter_idx,
            body.type,
            body.body,
            body.answer,
            node_id=body.node_id,
            hints=tuple(body.hints),
            explain=body.explain,
            source={"by": "user"},
        )
    except _HANDLED as error:
        _fail(error)
    return _question(made, with_answer=True)


@router.post("/questions/{question_id}/status", openapi_extra=_WRITE, responses=_ERRORS)
async def question_status(
    question_id: UUID,
    body: StatusBody,
    principal: BrowserPrincipal,
    service: Service,
    response: Response,
) -> QuestionReply:
    response.headers["Cache-Control"] = "no-store"
    try:
        return _question(
            await service.set_status(principal.tenant(), question_id, body.approved, body.version),
            with_answer=False,
        )
    except _HANDLED as error:
        _fail(error)


@router.post(
    "/questions/{question_id}/return",
    status_code=201,
    openapi_extra=_WRITE,
    responses={**_ERRORS, 429: {"model": ErrorEnvelope, "description": "Too many redos"}},
)
async def return_question(
    question_id: UUID, body: SendBack, request: Request, principal: BrowserPrincipal
) -> RedoReply:
    """Send a question back with the owner's words; the new version comes in as a draft."""
    return RedoReply(
        task_id=await send_back_learning(request, principal.tenant(), "question", question_id, body)
    )


@router.post("/exam/sessions", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def start_session(
    body: StartBody, principal: BrowserPrincipal, service: Service, response: Response
) -> SessionReply:
    response.headers["Cache-Control"] = "no-store"
    ctx = principal.tenant()
    try:
        made = await service.start(
            ctx,
            body.kind,
            book_id=body.book_id,
            chapter_idx=body.chapter_idx,
            count=body.count,
            allow_hints=body.allow_hints,
            timed=body.timed,
            retry_of=body.retry_of,
            preferred_types=tuple(body.preferred_types),
        )
        questions = [await service.store.get_question(ctx, q) for q in made.question_ids]
    except _HANDLED as error:
        _fail(error)
    return _session(made, questions, now=service.now())


@router.get("/exam/sessions", openapi_extra=_READ, responses=_ERRORS)
async def list_sessions(
    response: Response, principal: BrowserPrincipal, service: Service
) -> list[SessionReply]:
    response.headers["Cache-Control"] = "no-store"
    sessions = await service.store.sessions(principal.tenant())
    now = service.now()
    return [_session(s, now=now) for s in sessions]


@router.get("/exam/sessions/{session_id}", openapi_extra=_READ, responses=_ERRORS)
async def get_session(
    session_id: UUID, response: Response, principal: BrowserPrincipal, service: Service
) -> SessionReply:
    response.headers["Cache-Control"] = "no-store"
    ctx = principal.tenant()
    try:
        found = await service.store.get_session(ctx, session_id)
        questions = [await service.store.get_question(ctx, q) for q in found.question_ids]
        attempts = await service.store.attempts(ctx, session_id)
    except _HANDLED as error:
        _fail(error)
    return _session(found, questions, attempts, now=service.now())


@router.post("/exam/sessions/{session_id}/answers", openapi_extra=_WRITE, responses=_ERRORS)
async def answer(
    session_id: UUID,
    body: AnswerBody,
    request: Request,
    principal: BrowserPrincipal,
    service: Service,
    response: Response,
) -> ResultReply:
    response.headers["Cache-Control"] = "no-store"
    ctx = principal.tenant()
    try:
        done = await service.answer(
            ctx,
            session_id,
            body.question_id,
            body.response,
            sub_idx=body.sub_idx,
            give_up=body.give_up,
            expected_tries=body.expected_tries,
            expected_hints_used=body.expected_hints_used,
        )
    except _HANDLED as error:
        _fail(error)
    task = (
        await coach_task(request, ctx, "learning.grade", done.attempt_id)
        if done.coach_gradable and done.attempt_id is not None
        else None
    )
    return ResultReply(
        part=done.part,
        score=done.score,
        correct=done.correct,
        final=done.final,
        feedback=done.feedback,
        hints_used=done.hints_used,
        reveal=done.reveal,
        review_task_id=task,
    )


@router.post("/exam/sessions/{session_id}/hints", openapi_extra=_WRITE, responses=_ERRORS)
async def hint(
    session_id: UUID,
    body: HintBody,
    principal: BrowserPrincipal,
    service: Service,
    response: Response,
) -> HintReply:
    response.headers["Cache-Control"] = "no-store"
    try:
        text, used = await service.hint(
            principal.tenant(),
            session_id,
            body.question_id,
            body.sub_idx,
            expected_tries=body.expected_tries,
            expected_hints_used=body.expected_hints_used,
        )
    except _HANDLED as error:
        _fail(error)
    return HintReply(hint=text, hints_used=used)


@router.post("/exam/sessions/{session_id}/finish", openapi_extra=_WRITE, responses=_ERRORS)
async def finish(
    session_id: UUID,
    body: FinishBody,
    principal: BrowserPrincipal,
    service: Service,
    response: Response,
) -> SessionReply:
    response.headers["Cache-Control"] = "no-store"
    try:
        return _session(
            await service.finish(principal.tenant(), session_id, body.version), now=service.now()
        )
    except _HANDLED as error:
        _fail(error)


def question_writer(database: Database, clock: Clock, ids: IdSource):  # type: ignore[no-untyped-def]
    """The callable behind ``learning.question.write``: drafts only."""
    service = build_exams(database, clock, ids)

    async def write(ctx: TenantContext, args: JsonObject, author: str) -> str:
        try:
            book_id = UUID(str(args.get("book_id")))
            node = args.get("node_id")
            made = await service.add_question(
                ctx,
                book_id,
                int(str(args.get("chapter_idx", 0))),
                str(args.get("type")),
                args.get("body") if isinstance(args.get("body"), dict) else {},  # type: ignore[arg-type]
                args.get("answer"),
                node_id=UUID(str(node)) if node else None,
                hints=tuple(str(h) for h in (args.get("hints") or []))[:3],  # type: ignore[union-attr]
                explain=str(args.get("explain", ""))[:800],
                source={"by": author[:80]},
            )
        except ValueError:
            raise InvalidLearning("question") from None
        return f"已存为草稿题（{made.type}），等用户在考核中心采用。"

    return write
