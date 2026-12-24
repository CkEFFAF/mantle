"""Review councils (0018). Only the owner's browser session convenes one or adopts from it."""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.principal import Principal
from mantle.core.protocol import JsonObject
from mantle.research.candidates import Detail
from mantle.research.candidates import Review as Drafts
from mantle.review.changes import MAX_SHOWN, State, compared, outcome, unasked
from mantle.review.service import (
    Pick,
    Reviews,
    Subject,
    adopted,
    letter,
    places,
    said,
    span_of,
)
from mantle.substrate.database import DatabaseUnitOfWork
from mantle.substrate.duties_protocol import DutyConflict, DutyNotFound, DutyStatus
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict, LearningNotFound
from mantle.substrate.research_candidates import PostgresCandidateStore
from mantle.substrate.research_candidates_protocol import (
    CandidateConflict,
    CandidateNotFound,
    InvalidCandidate,
)
from mantle.substrate.reviews import PostgresReviewStore
from mantle.substrate.reviews_protocol import (
    MAX_SEATS,
    Council,
    CouncilStatus,
    InvalidReview,
    Lens,
    ReviewConflict,
    ReviewNotFound,
    Seat,
    Session,
    SubjectKind,
)

from ..authentication import BrowserPrincipal
from ..learning_reviews import KINDS, LearningDesk, learning_scope
from .conversations import Found, Stores
from .duties import Duties, check_returns
from .research_candidates import draft_request, draft_return

router = APIRouter(
    prefix="/v1/reviews",
    tags=["reviews"],
    responses={code: {"model": ErrorEnvelope} for code in (401, 403, 404, 409, 422)},
)
_META = {"x-mantle-idempotent": False}
type CouncilSubject = Literal[
    "research_draft", "learning_section", "learning_visual", "learning_question"
]
type Send = Callable[[DatabaseUnitOfWork], Awaitable[UUID]]
"""Sends it within a transaction and names the task that makes the change."""


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class CouncilConvene(_Body):
    kind: CouncilSubject
    scope: str = Field(min_length=1, max_length=1024)
    subject_id: UUID
    version: int = Field(strict=True, ge=1, le=2147483647)
    note: str = Field(default="", max_length=1000)
    changes_only: bool = False
    """Read only what changed since the opinions this version answers."""


class CouncilChange(_Body):
    version: int = Field(strict=True, ge=1, le=2147483647)


class CouncilReplan(CouncilChange):
    note: str = Field(default="", max_length=1000)


class Viewpoint(_Body):
    lens: str = Field(min_length=1, max_length=40, pattern=r"\S")
    looks_at: str = Field(min_length=1, max_length=400, pattern=r"\S")
    why: str = Field(default="", max_length=400)
    bot_id: UUID


class CouncilStart(CouncilReplan):
    seats: list[Viewpoint] = Field(min_length=1, max_length=MAX_SEATS)


class Picked(_Body):
    seat_id: UUID
    index: int = Field(strict=True, ge=0, le=99)
    text: str | None = Field(default=None, max_length=4000)


class CouncilAdopt(CouncilChange):
    picks: list[Picked] = Field(default_factory=list, max_length=80)
    own: list[Annotated[str, Field(max_length=4000)]] = Field(default_factory=list, max_length=20)


class KeepLens(_Body):
    lens: str = Field(min_length=1, max_length=40, pattern=r"\S")
    looks_at: str = Field(min_length=1, max_length=400, pattern=r"\S")


class LensReply(BaseModel):
    id: UUID
    lens: str
    looks_at: str


class OpinionReply(BaseModel):
    index: int
    quote: str
    start: int
    end: int
    problem: str
    suggestion: str
    importance: int
    place: int
    """Opinions with the same number are about the same sentence."""


class SeatReply(BaseModel):
    id: UUID
    lens: str
    looks_at: str
    why: str
    bot_id: UUID
    status: DutyStatus | None
    started_at: datetime | None
    ended_at: datetime | None
    opinions: list[OpinionReply]


class CouncilReply(BaseModel):
    id: UUID
    kind: SubjectKind
    scope: str
    subject_id: UUID
    subject_version: int
    current: bool
    """The content is still what the bots read, so opinions can be sent back."""
    title: str
    note: str
    status: CouncilStatus
    plan_failed: bool
    version: int
    created_at: datetime
    updated_at: datetime
    seats: list[SeatReply]
    adopted: int
    """How many opinions went back to the author."""
    writer: UUID | None
    """Who changes it."""
    changes_only: bool
    redone: UUID | None
    """The content that came back."""
    redo: Literal["making", "failed", "done"] | None
    """What became of the change the owner asked for."""


class PlaceReply(BaseModel):
    """Where a section stands in its book."""

    book_id: UUID
    space_id: UUID
    chapter: int


class ContentReply(BaseModel):
    """The words the bots read, for the owner to read beside their opinions."""

    title: str
    version: int
    text: str
    author: UUID | None
    figure: JsonObject | None
    place: PlaceReply | None


class AdoptedReply(BaseModel):
    """One thing the owner asked for, and the words that stood and now stand there."""

    bot_id: UUID | None
    lens: str
    asked: str
    state: State
    before: str
    after: str


class ChangeReply(BaseModel):
    before: str
    after: str


class RedoReply(BaseModel):
    """This version against the one the adopted opinions were about. It compares words, no more."""

    council_id: UUID
    suggested: bool
    """The changes are still suggestions in the text; the owner has kept none of them yet."""
    adopted: list[AdoptedReply]
    others: list[ChangeReply]
    """Changes nobody asked for by naming the place."""
    more: int
    changes: int


class CouncilPage(BaseModel):
    council: CouncilReply | None
    redo: RedoReply | None
    lenses: list[LensReply]


@dataclass(frozen=True, slots=True)
class Room:
    """Councils plus the content they can look at."""

    reviews: Reviews
    drafts: Drafts
    stores: Found
    learning: LearningDesk

    async def subject(
        self, principal: Principal, kind: SubjectKind, scope: str, subject_id: UUID
    ) -> Subject:
        """The content as it is now. ``ReviewConflict``: it was already decided on."""
        if kind in KINDS:
            if scope != learning_scope(principal.tenant()):
                raise ReviewNotFound
            return await self.learning.subject(principal.tenant(), kind, subject_id)
        detail = await self.drafts.get(principal, scope, subject_id)
        if not isinstance(detail, Detail) or detail.tool != "research.doc.draft":
            raise ReviewNotFound
        if detail.status != "pending":
            raise ReviewConflict
        return Subject(
            kind,
            detail.id,
            detail.version,
            scope,
            str(detail.proposal["name"]),
            str(detail.proposal["text"]),
            await draft_request(self.stores, principal.tenant(), detail),
            detail.bot_id,
            detail.bot_id,
        )

    async def current(self, principal: Principal, council: Council) -> Subject | None:
        """The content, while it is still what the bots read."""
        try:
            now = await self.subject(principal, council.kind, council.scope_id, council.subject_id)
        except (LookupError, ValueError):
            return None
        return now if now.version == council.subject_version else None

    async def send_back(self, principal: Principal, council: Council, note: str) -> Send:
        """Ready to go out; it happens in the transaction that records the adoption."""
        if council.kind in KINDS:
            now = await self.current(principal, council)
            if now is None:
                raise ReviewConflict
            change = await self.learning.send_back(principal.tenant(), now, note)

            async def learn(work: DatabaseUnitOfWork) -> UUID:
                return (await change(work)).id

            return learn
        draft = await draft_return(
            self.stores,
            self.drafts,
            principal,
            council.scope_id,
            council.subject_id,
            council.subject_version,
            note,
        )

        async def tell(work: DatabaseUnitOfWork) -> UUID:
            return (await draft(work))[1]

        return tell

    async def redo(
        self, principal: Principal, kind: SubjectKind, scope: str, subject_id: UUID
    ) -> RedoReply | None:
        tenant = principal.tenant()
        session = await self.reviews.store.answered(tenant, kind, subject_id)
        if session is None or session.council.scope_id != scope:
            return None
        try:
            now = await self.subject(principal, kind, scope, subject_id)
        except (LookupError, ValueError):
            return None  # Decided on already: nothing left to compare it for.
        council, text, waiting = session.council, now.content, None
        if kind == "learning_section":
            waiting = await self.learning.suggested(tenant, subject_id, council.updated_at)
        old, new = council.content, waiting or text
        changes, rows = compared(old, new), adopted(session)
        spans = [span for _, row in rows if (span := span_of(row)) is not None]
        others = unasked(changes, spans, old)
        items = []
        for seat, row in rows:
            span = span_of(row)
            found = None if span is None else outcome(old, new, changes, *span)
            items.append(
                AdoptedReply(
                    bot_id=seat.bot_id if seat else None,
                    lens=seat.lens if seat else "",
                    asked=str(row.get("text") or row["suggestion"]),
                    state=found.state if found else "own",
                    before=found.before if found else "",
                    after=found.after if found else "",
                )
            )
        return RedoReply(
            council_id=council.id,
            suggested=waiting is not None,
            adopted=items,
            others=[
                ChangeReply(before=c.before[:1200], after=c.after[:1200])
                for c in others[:MAX_SHOWN]
            ],
            more=max(0, len(others) - MAX_SHOWN),
            changes=len(changes),
        )

    async def reply(self, principal: Principal, session: Session) -> CouncilReply:
        c, numbers = session.council, places(session)
        record = c.adopted or {}
        parts = [record.get(key) for key in ("picks", "own")]
        now = await self.current(principal, c)
        return CouncilReply(
            id=c.id,
            kind=c.kind,
            scope=c.scope_id,
            subject_id=c.subject_id,
            subject_version=c.subject_version,
            current=now is not None,
            title=c.title,
            note=c.note,
            status=c.status,
            plan_failed=c.plan_failed,
            version=c.version,
            created_at=c.created_at,
            updated_at=c.updated_at,
            seats=[_seat(seat, numbers) for seat in session.seats],
            adopted=sum(len(part) for part in parts if isinstance(part, list)),
            writer=now.writer_bot_id if now is not None else c.author_bot_id,
            changes_only=c.previous_id is not None,
            redone=c.redone_id,
            redo="done"
            if c.redone_id
            else "failed"
            if c.redo_failed
            else "making"
            if c.redo_id
            else None,
        )


def _seat(seat: Seat, numbers: dict[str, int]) -> SeatReply:
    return SeatReply(
        id=seat.id,
        lens=seat.lens,
        looks_at=seat.looks_at,
        why=seat.why,
        bot_id=seat.bot_id,
        status=seat.status,
        started_at=seat.started_at,
        ended_at=seat.ended_at,
        opinions=[
            OpinionReply.model_validate({**row, "index": n, "place": numbers[f"{seat.id}:{n}"]})
            for n, row in enumerate(said(seat))
        ],
    )


async def room(stores: Stores) -> Room:
    db, clock = stores.database, stores.clock
    return Room(
        Reviews(PostgresReviewStore(db), stores.bots, clock, stores.ids),
        Drafts(PostgresCandidateStore(db, PostgresEventLog(db, clock)), clock),
        stores,
        LearningDesk(Duties(db, clock, stores.ids)),
    )


Councils = Annotated[Room, Depends(room)]


@contextmanager
def _errors(response: Response) -> Iterator[None]:
    response.headers["Cache-Control"] = "private, no-store"
    try:
        yield
    except (ReviewNotFound, CandidateNotFound, LearningNotFound, DutyNotFound):
        raise MantleError(ErrorCode.NOT_FOUND, "Review unavailable", status_code=404) from None
    except (ReviewConflict, CandidateConflict, LearningConflict, DutyConflict):
        raise MantleError(ErrorCode.STATE_CONFLICT, "Review changed", status_code=409) from None
    except (InvalidReview, InvalidCandidate, InvalidLearning):
        raise MantleError(ErrorCode.VALIDATION_FAILED, "Invalid review", status_code=422) from None


@router.get("")
async def latest_review(
    kind: CouncilSubject,
    scope: str,
    subject_id: UUID,
    principal: BrowserPrincipal,
    rooms: Councils,
    response: Response,
) -> CouncilPage:
    """The latest council on this content, and the viewpoints the owner kept."""
    with _errors(response):
        tenant, store = principal.tenant(), rooms.reviews.store
        session = await store.latest(tenant, kind, subject_id)
        if session is not None and session.council.scope_id != scope:
            raise ReviewNotFound
        return CouncilPage(
            council=None if session is None else await rooms.reply(principal, session),
            redo=await rooms.redo(principal, kind, scope, subject_id),
            lenses=[
                LensReply(id=x.id, lens=x.lens, looks_at=x.looks_at)
                for x in await store.lenses(tenant)
            ],
        )


@router.post("", status_code=201, openapi_extra=_META)
async def convene_review(
    body: CouncilConvene, principal: BrowserPrincipal, rooms: Councils, response: Response
) -> CouncilReply:
    """Open a council: a model reads the content and proposes who should look at what."""
    with _errors(response):
        subject = await rooms.subject(principal, body.kind, body.scope, body.subject_id)
        if subject.version != body.version:
            raise ReviewConflict
        call = rooms.reviews.follow if body.changes_only else rooms.reviews.convene
        session = await call(principal.tenant(), subject, body.note)
        return await rooms.reply(principal, session)


@router.get("/content")
async def review_content(
    kind: CouncilSubject,
    scope: str,
    subject_id: UUID,
    principal: BrowserPrincipal,
    rooms: Councils,
    response: Response,
) -> ContentReply:
    """The content as it is now, in the words a council reads. A question comes with its answer."""
    with _errors(response):
        now = await rooms.subject(principal, kind, scope, subject_id)
        place = await rooms.learning.place(principal.tenant(), kind, subject_id)
        return ContentReply(
            title=now.title,
            version=now.version,
            text=now.content,
            author=now.author_bot_id,
            figure=await rooms.learning.figure(principal.tenant(), kind, subject_id),
            place=PlaceReply.model_validate(place) if place else None,
        )


@router.get("/{council_id}")
async def get_review(
    council_id: UUID, principal: BrowserPrincipal, rooms: Councils, response: Response
) -> CouncilReply:
    with _errors(response):
        return await rooms.reply(
            principal, await rooms.reviews.store.get(principal.tenant(), council_id)
        )


@router.post("/{council_id}/replan", openapi_extra=_META)
async def replan_review(
    council_id: UUID,
    body: CouncilReplan,
    principal: BrowserPrincipal,
    rooms: Councils,
    response: Response,
) -> CouncilReply:
    """Propose other viewpoints, with the owner's words in mind."""
    with _errors(response):
        session = await rooms.reviews.store.replan(
            principal.tenant(),
            council_id,
            body.version,
            body.note.strip(),
            rooms.stores.clock.now(),
        )
        return await rooms.reply(principal, session)


@router.post("/{council_id}/start", openapi_extra=_META)
async def start_review(
    council_id: UUID,
    body: CouncilStart,
    principal: BrowserPrincipal,
    rooms: Councils,
    response: Response,
) -> CouncilReply:
    """The owner's final list of viewpoints; each one becomes a separate, read-only task."""
    with _errors(response):
        opened = await rooms.reviews.store.get(principal.tenant(), council_id)
        if await rooms.current(principal, opened.council) is None:
            raise ReviewConflict  # The bots would read an older version for nothing.
        session = await rooms.reviews.start(
            principal.tenant(),
            council_id,
            body.version,
            body.note,
            [(s.lens, s.looks_at, s.why, s.bot_id) for s in body.seats],
        )
        return await rooms.reply(principal, session)


@router.post("/{council_id}/seats/{seat_id}/retry", openapi_extra=_META)
async def retry_review_seat(
    council_id: UUID,
    seat_id: UUID,
    principal: BrowserPrincipal,
    rooms: Councils,
    response: Response,
) -> CouncilReply:
    with _errors(response):
        session = await rooms.reviews.retry(principal.tenant(), council_id, seat_id)
        return await rooms.reply(principal, session)


@router.post("/{council_id}/stop", openapi_extra=_META)
async def stop_review(
    council_id: UUID,
    body: CouncilChange,
    principal: BrowserPrincipal,
    rooms: Councils,
    response: Response,
) -> CouncilReply:
    """Finished opinions stay and can still be adopted."""
    with _errors(response):
        session = await rooms.reviews.store.stop(
            principal.tenant(), council_id, body.version, rooms.stores.clock.now()
        )
        return await rooms.reply(principal, session)


@router.post("/{council_id}/adopt", openapi_extra=_META, responses={429: {"model": ErrorEnvelope}})
async def adopt_review(
    request: Request,
    council_id: UUID,
    body: CouncilAdopt,
    principal: BrowserPrincipal,
    rooms: Councils,
    response: Response,
) -> CouncilReply:
    """Send what the owner ticked back to the author. Recording it and sending it is one step."""
    with _errors(response):
        tenant = principal.tenant()
        session = await rooms.reviews.store.get(tenant, council_id)
        picks = [Pick(p.seat_id, p.index, p.text) for p in body.picks]
        note, record = letter(session, picks, body.own)
        if session.council.kind in KINDS:
            await check_returns(request, tenant)
        send = await rooms.send_back(principal, session.council, note)
        async with rooms.stores.database.unit_of_work(tenant) as work:
            await rooms.reviews.adopt(tenant, session, body.version, record, work=work)
            await rooms.reviews.store.handed(tenant, council_id, await send(work), work=work)
        request.app.state.supervision_wake.set()
        return await rooms.reply(principal, await rooms.reviews.store.get(tenant, council_id))


@router.post("/{council_id}/resend", openapi_extra=_META, responses={429: {"model": ErrorEnvelope}})
async def resend_review(
    request: Request,
    council_id: UUID,
    principal: BrowserPrincipal,
    rooms: Councils,
    response: Response,
) -> CouncilReply:
    """The bot failed to make the change: ask for it once more, in the same words."""
    with _errors(response):
        tenant, store = principal.tenant(), rooms.reviews.store
        council = (await store.get(tenant, council_id)).council
        if council.kind not in KINDS or not council.redo_failed or council.redo_id is None:
            raise ReviewConflict
        await check_returns(request, tenant)
        send = await rooms.learning.duties.again(tenant, council.redo_id)
        async with rooms.stores.database.unit_of_work(tenant) as work:
            task = await send(work)
            await store.handed(tenant, council_id, task.id, after=council.redo_id, work=work)
        return await rooms.reply(principal, await store.get(tenant, council_id))


@router.post("/lenses", status_code=204, openapi_extra=_META)
async def keep_lens(
    body: KeepLens, principal: BrowserPrincipal, rooms: Councils, response: Response
) -> None:
    """Keep a viewpoint for later. The same name replaces the earlier one."""
    with _errors(response):
        lens = Lens(
            rooms.stores.ids(), body.lens.strip(), body.looks_at.strip(), rooms.stores.clock.now()
        )
        await rooms.reviews.store.keep(principal.tenant(), lens)


@router.delete("/lenses/{lens_id}", status_code=204, openapi_extra=_META)
async def forget_lens(
    lens_id: UUID, principal: BrowserPrincipal, rooms: Councils, response: Response
) -> None:
    with _errors(response):
        await rooms.reviews.store.forget(principal.tenant(), lens_id)
