"""Point at any research object, see it in short, and follow what it is connected to (0019 §3).

For the owner's browser. Search words and references travel in bodies, never in URLs.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.research.citations import Citations, State
from mantle.substrate.research_citations import PostgresCitationStore
from mantle.substrate.research_citations_protocol import MAX_MARKS, Citation
from mantle.substrate.research_protocol import InvalidResearch, ResearchNotFound
from mantle.substrate.research_refs import PostgresResearchRefs
from mantle.substrate.research_refs_protocol import (
    MAX_REFS,
    RefEntry,
    RefKind,
    Relation,
    ResearchRefs,
    parse_ref,
)

from ..authentication import BrowserPrincipal, identity_database
from .device_files import read_text
from .devices import RegistryDependency
from .research import check_scope_owner
from .sharing import ShareStoreDependency

router = APIRouter(
    prefix="/v1/research/refs",
    tags=["research"],
    responses={code: {"model": ErrorEnvelope} for code in (401, 403, 404, 422)},
)
_META = {"x-mantle-idempotent": False}
Scope = Annotated[str, Field(min_length=1, max_length=1024)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class ObjectSearch(_Body):
    scope: Scope
    q: str = Field(default="", max_length=200, repr=False)
    kinds: list[RefKind] = Field(default_factory=list, max_length=11)


class ObjectResolve(_Body):
    scope: Scope
    refs: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(
        min_length=1, max_length=MAX_REFS
    )


class ObjectReply(BaseModel):
    kind: RefKind
    id: UUID
    ref: str
    title: str
    status: str
    summary: str
    updated_at: datetime | None


class ExcerptReply(BaseModel):
    text: str
    page: int | None
    kind: str
    label: str


class ResolvedObject(BaseModel):
    ref: str
    object: ObjectReply | None
    """Nothing of this project has that name."""
    excerpt: ExcerptReply | None


class ObjectRelation(BaseModel):
    object: ObjectReply
    rel: str
    anchor: str


class ObjectCard(BaseModel):
    object: ObjectReply
    body: str
    facts: dict[str, JsonValue]
    out: list[ObjectRelation]
    into: list[ObjectRelation]


class CitationLookup(_Body):
    scope: Scope
    numbers: list[Annotated[int, Field(ge=1, le=999_999_999)]] = Field(
        min_length=1, max_length=MAX_MARKS
    )


class CitationReply(BaseModel):
    number: int
    state: State
    """``checked``: the source still says it. For a file, that it did at ``checked_at``."""
    quote: str
    ref: str
    object: ObjectReply | None
    device_id: UUID | None
    device_name: str
    path: str
    line: int | None
    bot_id: UUID | None
    checked_at: datetime
    kept: bool
    """The server has the whole file as it was cited, so it opens without the device."""


class CopyLookup(_Body):
    scope: Scope
    number: int = Field(ge=1, le=999_999_999)


class CopyReply(BaseModel):
    name: str
    text: str
    line: int | None
    quote: str
    checked_at: datetime


class KeepReply(BaseModel):
    kept: list[int]
    changed: list[int]
    """The file no longer has the quote, so there is nothing to keep it for."""
    failed: list[int]
    """The device is away or the file could not be read."""


async def citations(request: Request) -> Citations:
    return Citations(
        PostgresCitationStore(await identity_database(request)),
        request.app.state.research_clock,
        request.app.state.research_ids,
    )


async def refs(request: Request) -> ResearchRefs:
    return PostgresResearchRefs(await identity_database(request))


Service = Annotated[ResearchRefs, Depends(refs)]
Quotes = Annotated[Citations, Depends(citations)]


@contextmanager
def _errors(response: Response) -> Iterator[None]:
    response.headers["Cache-Control"] = "private, no-store"
    try:
        yield
    except (ResearchNotFound, InvalidResearch):
        raise MantleError(
            ErrorCode.NOT_FOUND, "Research object unavailable", status_code=404
        ) from None


def _object(entry: RefEntry) -> ObjectReply:
    return ObjectReply(
        kind=entry.kind,
        id=entry.id,
        ref=entry.ref,
        title=entry.title,
        status=entry.status,
        summary=entry.summary,
        updated_at=entry.updated_at,
    )


def _relation(row: Relation) -> ObjectRelation:
    return ObjectRelation(object=_object(row.entry), rel=row.rel, anchor=row.anchor)


@router.post("/search", openapi_extra=_META)
async def search_objects(
    body: ObjectSearch, principal: BrowserPrincipal, service: Service, response: Response
) -> list[ObjectReply]:
    """Up to 30 objects of the project, papers included; the latest first when nothing is typed."""
    check_scope_owner(principal, body.scope)
    with _errors(response):
        rows = await service.search(principal.tenant(), body.scope, body.q, body.kinds)
        return [_object(row) for row in rows]


@router.post("/resolve", openapi_extra=_META)
async def resolve_objects(
    body: ObjectResolve, principal: BrowserPrincipal, service: Service, response: Response
) -> list[ResolvedObject]:
    """What ``[[...]]`` stands for, in the order asked."""
    check_scope_owner(principal, body.scope)
    parsed = {raw: parse_ref(raw) for raw in body.refs}
    with _errors(response):
        rows = await service.resolve(
            principal.tenant(), body.scope, [ref for ref in parsed.values() if ref is not None]
        )
    known = {row.raw: row for row in rows}
    replies = []
    for raw, ref in parsed.items():
        row = None if ref is None else known.get(ref.raw)
        cut = None if row is None else row.excerpt
        replies.append(
            ResolvedObject(
                ref=raw,
                object=None if row is None or row.entry is None else _object(row.entry),
                excerpt=None
                if cut is None
                else ExcerptReply(text=cut.text, page=cut.page, kind=cut.kind, label=cut.label),
            )
        )
    return replies


@router.post("/citations", openapi_extra=_META)
async def cited_sources(
    body: CitationLookup, principal: BrowserPrincipal, service: Quotes, response: Response
) -> list[CitationReply]:
    """What the marks ``[^s3]`` stand for, compared with the source again. Unknown ones are left out.

    A file on a device is not read for this, so no device is woken by opening a document.
    """
    check_scope_owner(principal, body.scope)
    with _errors(response):
        rows = await service.show(principal.tenant(), body.scope, body.numbers)
    return [
        CitationReply(
            number=row.citation.number,
            state=row.state,
            quote=row.citation.quote,
            ref=row.citation.ref,
            object=None if row.entry is None else _object(row.entry),
            device_id=row.citation.device_id,
            device_name=row.citation.device_name,
            path=row.citation.path,
            line=row.citation.line,
            bot_id=row.citation.bot_id,
            checked_at=row.citation.checked_at,
            kept=row.citation.kept,
        )
        for row in rows
    ]


@router.post("/citations/copy", openapi_extra=_META)
async def cited_copy(
    body: CopyLookup, principal: BrowserPrincipal, service: Quotes, response: Response
) -> CopyReply:
    """A cited device file as it was when it was cited."""
    check_scope_owner(principal, body.scope)
    with _errors(response):
        try:
            row, text = await service.copy(principal.tenant(), body.scope, body.number)
        except LookupError:
            raise ResearchNotFound from None
    name = re.split(r"[\\/]", row.path)[-1]
    return CopyReply(
        name=name, text=text, line=row.line, quote=row.quote, checked_at=row.checked_at
    )


@router.post("/citations/keep", openapi_extra=_META)
async def keep_cited_files(
    request: Request,
    body: CitationLookup,
    principal: BrowserPrincipal,
    service: Quotes,
    registry: RegistryDependency,
    shares: ShareStoreDependency,
    response: Response,
) -> KeepReply:
    """Read files that were cited before copies were kept, and keep them now. Asked for by the
    owner, so it reads the way the file panel does and needs no approval of a bot."""
    check_scope_owner(principal, body.scope)
    ctx = principal.tenant()
    reply = KeepReply(kept=[], changed=[], failed=[])
    with _errors(response):
        files: dict[tuple[UUID, str], list[Citation]] = {}
        for row in await service.without_copy(ctx, body.scope, body.numbers):
            assert row.device_id is not None
            files.setdefault((row.device_id, row.path), []).append(row)
        for (device, path), rows in files.items():
            try:
                text = await read_text(request, device, principal, path, registry, shares)
            except MantleError:
                reply.failed += [row.number for row in rows]
                continue
            for row in rows:
                saved = await service.keep_copy(ctx, row, text)
                place = reply.changed if saved is None else reply.kept
                (reply.failed if saved and not saved.kept else place).append(row.number)
    return reply


@router.get("/{kind}/{object_id}")
async def object_card(
    kind: RefKind,
    object_id: UUID,
    scope: Annotated[str, Query(min_length=1, max_length=1024)],
    principal: BrowserPrincipal,
    service: Service,
    response: Response,
) -> ObjectCard:
    """One object with what it refers to and what refers to it."""
    check_scope_owner(principal, scope)
    with _errors(response):
        card = await service.card(principal.tenant(), scope, kind, object_id)
    return ObjectCard(
        object=_object(card.entry),
        body=card.body,
        facts=card.facts,
        out=[_relation(row) for row in card.out],
        into=[_relation(row) for row in card.into],
    )
