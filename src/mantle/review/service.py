"""Convene a council, start it, and turn what the owner ticked into one message (0018)."""

from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from uuid import UUID

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_protocol import Bot, BotStore
from mantle.substrate.duties_protocol import OPINION, DutyTask
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.reviews_protocol import (
    MAX_SEATS,
    Council,
    InvalidReview,
    ReviewConflict,
    ReviewNotFound,
    ReviewStore,
    Seat,
    Session,
    SubjectKind,
)

from . import opinions, viewpoints

MAX_LETTER = 40_000
type Ask = Callable[[TenantContext, str, str, str], Awaitable[str]]
"""One model answer without a bot: context, project, instructions, question."""


@dataclass(frozen=True, slots=True)
class Subject:
    """What a council looks at, read by whoever owns that kind of content."""

    kind: SubjectKind
    id: UUID
    version: int
    scope_id: str
    title: str
    content: str
    purpose: str = ""
    author_bot_id: UUID | None = None
    writer_bot_id: UUID | None = None
    """Who gets it back. Not always the author: a duty may have been given to someone else."""


@dataclass(frozen=True, slots=True)
class Pick:
    seat_id: UUID
    index: int
    text: str | None = None
    """The owner's wording, instead of the bot's problem and suggestion."""


def said(seat: Seat) -> list[JsonObject]:
    rows = (seat.output or {}).get("opinions")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def places(session: Session) -> dict[str, int]:
    """One number for all opinions about the same place, keyed ``seat:index``."""
    return opinions.grouped(
        {
            f"{seat.id}:{n}": (int(str(row["start"])), int(str(row["end"])))
            for seat in session.seats
            for n, row in enumerate(said(seat))
        }
    )


def letter(session: Session, picks: Sequence[Pick], own: Sequence[str]) -> tuple[str, JsonObject]:
    """The words sent to the author, and the record of what was taken."""
    seats = {seat.id: seat for seat in session.seats}
    if len({(p.seat_id, p.index) for p in picks}) != len(picks):
        raise InvalidReview("picks")
    lines: list[str] = []
    taken: list[JsonObject] = []
    for pick in picks:
        seat = seats.get(pick.seat_id)
        rows = [] if seat is None else said(seat)
        if seat is None or not 0 <= pick.index < len(rows):
            raise InvalidReview("picks")
        row = rows[pick.index]
        text = (pick.text or "").strip()
        body = f"要求：{text}" if text else f"问题：{row['problem']}\n改法：{row['suggestion']}"
        quote = " ".join(str(row["quote"]).split())
        lines.append(f"{len(lines) + 1}. 原文「{quote}」\n{body}")
        entry: JsonObject = {"seat": str(seat.id), "index": pick.index}
        taken.append({**entry, "text": text} if text else entry)
    words = [text.strip() for text in own if text.strip()]
    lines += [f"{n}. {text}" for n, text in enumerate(words, len(lines) + 1)]
    if not lines:
        raise InvalidReview("picks")
    text = "\n\n".join(lines)
    if len(text) > MAX_LETTER or "\x00" in text:
        raise InvalidReview("letter")
    count = Counter(pick.seat_id for pick in picks)
    record: JsonObject = {
        "picks": list(taken),
        "own": list(words),
        "lenses": [
            {"lens": seat.lens, "raised": len(said(seat)), "adopted": count[seat.id]}
            for seat in session.seats
            if seat.output is not None
        ],
    }
    return text, record


class Reviews:
    def __init__(self, store: ReviewStore, bots: BotStore, clock: Clock, ids: IdSource) -> None:
        self.store, self.bots, self.clock, self.ids = store, bots, clock, ids

    async def available(self, ctx: TenantContext, scope: str, kind: SubjectKind) -> list[Bot]:
        """Active bots of the project the content belongs to. Learning has no list of its own: any
        active bot may take its duties, so any may be asked (0018 §7)."""
        return [
            bot
            for bot in await self.bots.list_bots(ctx)
            if bot.status == "active" and (kind != "research_draft" or scope in bot.projects)
        ]

    async def convene(self, ctx: TenantContext, subject: Subject, note: str = "") -> Session:
        now = self.clock.now()
        council = Council(
            self.ids(),
            subject.scope_id,
            subject.kind,
            subject.id,
            subject.version,
            subject.title[:300],
            subject.content,
            subject.purpose[:4000],
            subject.author_bot_id,
            now,
            now,
            note.strip(),
        )
        await self.store.open(ctx, council)
        return Session(council)

    async def plan(self, ctx: TenantContext, council_id: UUID, version: int, ask: Ask) -> None:
        """Ask a model which viewpoints this content needs. Without an answer the owner writes them."""
        council = (await self.store.get(ctx, council_id)).council
        if council.status != "planning" or council.version != version:
            return
        request = viewpoints.Request(
            council,
            await self.available(ctx, council.scope_id, council.kind),
            await self.store.history(ctx, council.kind),
            await self.store.lenses(ctx),
        )
        seats: list[Seat] = []
        if request.bots:
            question = viewpoints.question(request)
            try:
                raw = await ask(ctx, council.scope_id, viewpoints.INSTRUCTION, question)
                seats = viewpoints.proposed(raw, request, self.ids)
            except (RuntimeError, ValueError, TimeoutError):
                seats = []
        try:
            await self.store.planned(ctx, council_id, version, seats, self.clock.now())
        except ReviewConflict:
            return  # Stopped or started by hand meanwhile.

    def _task(
        self, council: Council, seat: Seat, bot: Bot, task_id: UUID, others: Sequence[str]
    ) -> DutyTask:
        return DutyTask(
            task_id,
            bot.id,
            OPINION,
            {
                "council_id": str(council.id),
                "seat_id": str(seat.id),
                "project": council.scope_id,
            },
            {
                "viewpoint": {"name": seat.lens, "looks_at": seat.looks_at, "why": seat.why},
                # Only what the others look at, so nobody repeats them; never what they said.
                "others": list(others),
                "focus": council.note,
                "title": council.title,
                "purpose": council.purpose,
                "content": council.content,
            },
            self.clock.now(),
            scope_id=bot.scope_id,
            description=f"{council.title} · {seat.lens}",
        )

    async def start(
        self,
        ctx: TenantContext,
        council_id: UUID,
        version: int,
        note: str,
        wanted: Sequence[tuple[str, str, str, UUID]],
    ) -> Session:
        council = replace((await self.store.get(ctx, council_id)).council, note=note.strip())
        bots = {bot.id: bot for bot in await self.available(ctx, council.scope_id, council.kind)}
        if not 1 <= len(wanted) <= MAX_SEATS:
            raise InvalidReview("seats")
        seats, tasks = [], []
        for lens, looks_at, why, bot_id in wanted:
            if bot_id not in bots:
                raise ReviewNotFound
            seat = Seat(self.ids(), lens.strip(), looks_at.strip(), why.strip(), bot_id, self.ids())
            assert seat.task_id is not None
            others = [other[0].strip() for other in wanted if other[0].strip() != seat.lens]
            seats.append(seat)
            tasks.append(self._task(council, seat, bots[bot_id], seat.task_id, others))
        return await self.store.start(
            ctx, council_id, version, council.note, seats, tasks, self.clock.now()
        )

    async def retry(self, ctx: TenantContext, council_id: UUID, seat_id: UUID) -> Session:
        session = await self.store.get(ctx, council_id)
        seat = next((s for s in session.seats if s.id == seat_id), None)
        if seat is None:
            raise ReviewNotFound
        council = session.council
        bots = {bot.id: bot for bot in await self.available(ctx, council.scope_id, council.kind)}
        if seat.bot_id not in bots:
            raise ReviewConflict
        others = [other.lens for other in session.seats if other.id != seat_id]
        task = self._task(council, seat, bots[seat.bot_id], self.ids(), others)
        return await self.store.retry(ctx, council_id, seat_id, task, self.clock.now())

    async def adopt(
        self,
        ctx: TenantContext,
        session: Session,
        version: int,
        record: JsonObject,
        *,
        work: UnitOfWork | None = None,
    ) -> Session:
        return await self.store.adopt(
            ctx, session.council.id, version, record, self.clock.now(), work=work
        )
