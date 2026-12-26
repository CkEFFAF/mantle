"""The workshop of one book: how far it is, what is made right now, pause and continue (0009 §4)."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorEnvelope
from mantle.core.protocol import JsonObject
from mantle.learning.workshop import StepState, checks_of, issues_of, parts_of, planned
from mantle.substrate.duties_protocol import DutyTask

from ..authentication import BrowserPrincipal
from ..learning_pipeline import Pipeline
from .duties import _errors, check_returns, services

router = APIRouter(
    prefix="/v1/learning/books/{book_id}/workshop",
    tags=["learning"],
    responses={code: {"model": ErrorEnvelope} for code in (401, 403, 404, 409, 422)},
)
_META = {"x-mantle-idempotent": False}
MOST_LOG = 60


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StepReply(_Body):
    role: str
    state: StepState
    done: int
    total: int
    now: list[str]
    since: datetime | None


class SectionLine(_Body):
    id: UUID
    idx: int
    title: str
    rich: bool
    """It is told step by step, with more than plain paragraphs."""


class ChapterLine(_Body):
    id: UUID
    idx: int
    title: str
    status: str
    version: int
    parts: list[JsonObject]
    missing: list[str]
    planned: int
    sections: list[SectionLine]


class CandidateLine(_Body):
    id: UUID
    title: str
    version: int


class CheckLine(_Body):
    task_id: UUID
    chapter_idx: int
    section_id: UUID
    section_idx: int
    title: str
    issues: list[JsonObject]
    decision: str | None


class LogLine(_Body):
    id: UUID
    duty: str
    bot_id: UUID
    status: str
    text: str
    created_at: datetime
    changed_at: datetime | None
    chapter_idx: int | None
    section_id: UUID | None
    decision: str | None


class WorkshopReply(_Body):
    book_id: UUID
    percent: int
    working: bool
    can_continue: bool
    steps: list[StepReply]
    chapters: list[ChapterLine]
    visuals: list[CandidateLine]
    checks: list[CheckLine]
    log: list[LogLine]


class CountReply(_Body):
    tasks: int


class RewriteBody(_Body):
    section_ids: list[UUID] = Field(min_length=1, max_length=20)


class SettleBody(_Body):
    accept: bool = Field(strict=True)


class SettleReply(_Body):
    task_id: UUID | None


async def pipeline(request: Request) -> Pipeline:
    return Pipeline(await services(request))


def _decision(task: DutyTask) -> str | None:
    decision = (task.feedback or {}).get("decision")
    return str(decision) if decision else None


Service = Annotated[Pipeline, Depends(pipeline)]


@router.get("", openapi_extra=_META)
async def look(
    book_id: UUID, response: Response, principal: BrowserPrincipal, service: Service
) -> WorkshopReply:
    response.headers["Cache-Control"] = "no-store"
    with _errors():
        found = await service.look(principal.tenant(), book_id)
    checks: list[CheckLine] = []
    current = {t.id for t in checks_of(e.task for e in found.progress.log).values()}
    for entry in found.progress.log:
        section, chapter, issues = entry.section, entry.chapter, issues_of(entry.task)
        if entry.task.id not in current or not issues or not section or not chapter:
            continue
        checks.append(
            CheckLine(
                task_id=entry.task.id,
                chapter_idx=chapter.idx,
                section_id=section.id,
                section_idx=section.idx,
                title=section.title,
                issues=issues,
                decision=_decision(entry.task),
            )
        )
    checks.sort(key=lambda c: (c.chapter_idx, c.section_idx))
    return WorkshopReply(
        book_id=found.book.id,
        percent=found.progress.percent,
        working=found.progress.working,
        can_continue=found.can_continue,
        steps=[
            StepReply(
                role=s.role, state=s.state, done=s.done, total=s.total, now=[*s.now], since=s.since
            )
            for s in found.progress.steps
        ],
        chapters=[
            ChapterLine(
                id=c.id,
                idx=c.idx,
                title=c.title,
                status=c.status,
                version=c.version,
                parts=parts_of(c),
                missing=[str(m) for m in missing]
                if isinstance(missing := c.outline.get("missing"), list)
                else [],
                planned=planned(c, found.sections[c.id]),
                sections=[
                    SectionLine(
                        id=s.id,
                        idx=s.idx,
                        title=s.title,
                        rich=any(b.get("t") == "step" for b in s.blocks)
                        and any(
                            b.get("t") in ("cmp", "flow", "list", "table", "code", "fig")
                            for b in s.blocks
                        ),
                    )
                    for s in found.sections[c.id]
                ],
            )
            for c in found.chapters
        ],
        visuals=[CandidateLine(id=v.id, title=v.title, version=v.version) for v in found.visuals],
        checks=checks,
        log=[
            LogLine(
                id=e.task.id,
                duty=e.task.duty,
                bot_id=e.task.bot_id,
                status=e.task.status,
                text=e.text,
                created_at=e.task.created_at,
                changed_at=e.task.changed_at,
                chapter_idx=e.chapter.idx if e.chapter else None,
                section_id=e.section.id if e.section else None,
                decision=_decision(e.task),
            )
            for e in found.progress.log[:MOST_LOG]
        ],
    )


@router.post("/continue", openapi_extra=_META)
async def carry_on(book_id: UUID, principal: BrowserPrincipal, service: Service) -> CountReply:
    """Make what is missing: outlines, the next section of each chapter, checks, diagrams, questions."""
    with _errors():
        return CountReply(tasks=await service.carry_on(principal.tenant(), book_id))


@router.post("/pause", openapi_extra=_META)
async def pause(book_id: UUID, principal: BrowserPrincipal, service: Service) -> CountReply:
    """Stop what is queued or being made. Nothing that is already written is lost."""
    with _errors():
        return CountReply(tasks=await service.pause(principal.tenant(), book_id))


@router.post("/rewrite", openapi_extra=_META)
async def rewrite(
    book_id: UUID,
    body: RewriteBody,
    request: Request,
    principal: BrowserPrincipal,
    service: Service,
) -> CountReply:
    """Have sections written anew. Their present text stays in the history of the section."""
    ctx = principal.tenant()
    await check_returns(request, ctx)
    with _errors():
        return CountReply(tasks=await service.rewrite(ctx, book_id, body.section_ids))


@router.post("/checks/{task_id}", openapi_extra=_META)
async def settle(
    book_id: UUID,
    task_id: UUID,
    body: SettleBody,
    request: Request,
    principal: BrowserPrincipal,
    service: Service,
) -> SettleReply:
    """Have the writer make the changes a check asks for, or leave the section as it is."""
    if body.accept:
        await check_returns(request, principal.tenant())
    with _errors():
        made = await service.settle(principal.tenant(), book_id, task_id, body.accept)
    return SettleReply(task_id=made.id if made else None)
