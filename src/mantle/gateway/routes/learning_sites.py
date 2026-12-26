"""Public learning sites over HTTP (m31 §4.14; L-12).

Publishing and taking down need a recent password check; the public read needs no session and
returns only the snapshot (finalized chapters, no node ids, unsourced sentences excluded). Public
notes, approved figures and the knowledge map are added only when the owner asks, and are part of the preview. An
export is the same reviewed content as a zip: nothing is published, and no copy is kept here.
"""

import asyncio
from datetime import datetime
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.learning.sites import Extras, MapMode, Pictures, preview, publish, reviewed
from mantle.learning.visual_checker import CheckerUnavailable, draw_stills
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_content import PostgresContentStore
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict, LearningNotFound
from mantle.substrate.learning_sites import PostgresSiteStore, public_site
from mantle.substrate.learning_visuals import PostgresVisualStore

from ..authentication import BrowserPrincipal, RecentPrincipal, identity_database
from .learning_site_html import public_page, static_site

router = APIRouter(tags=["learning"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication or recent confirmation required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Site unavailable"},
    409: {"model": ErrorEnvelope, "description": "Preview has changed"},
    422: {"model": ErrorEnvelope, "description": "Nothing to publish, or too much for one site"},
}
_RW = {"x-mantle-idempotent": False}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReviewedBody(_Body):
    preview_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    notes: bool = False
    map: MapMode = "none"
    figures: bool = False


class PublishBody(ReviewedBody):
    keep_unsourced: Literal[False] = False


class PreviewReply(_Body):
    manifest: JsonObject
    preview_digest: str


class SiteReply(_Body):
    live: bool
    slug: str | None = None
    path: str | None = None
    published_at: datetime | None = None
    chapters: int = 0


class PublicReply(_Body):
    manifest: JsonObject
    published_at: datetime


type _Stores = tuple[PostgresContentStore, PostgresSiteStore, PostgresLearningStore, Pictures]


async def _stores(request: Request) -> _Stores:
    database = await identity_database(request)
    return (
        PostgresContentStore(database),
        PostgresSiteStore(database),
        PostgresLearningStore(database),
        Pictures(PostgresVisualStore(database), draw_stills),
    )


Stores = Annotated[_Stores, Depends(_stores)]


def _refuse(error: InvalidLearning) -> NoReturn:
    if isinstance(error, CheckerUnavailable):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED,
            "The figures could not be drawn",
            status_code=422,
            details={"reason": "figures"},
        ) from None
    message = (
        "Too much for one site" if str(error) == "size" else "No finalized chapters to publish"
    )
    raise MantleError(
        ErrorCode.VALIDATION_FAILED,
        message,
        status_code=422,
        details={"reason": "size" if str(error) == "size" else "chapters"},
    ) from None


@router.get("/v1/learning/books/{book_id}/site", openapi_extra=_RW, responses=_ERRORS)
async def site_status(
    book_id: UUID, response: Response, principal: BrowserPrincipal, stores: Stores
) -> SiteReply:
    response.headers["Cache-Control"] = "no-store"
    content, sites, web, pictures = stores
    ctx = principal.tenant()
    try:
        await content.get_book(ctx, book_id)
    except LearningNotFound:
        raise MantleError(ErrorCode.NOT_FOUND, "Site unavailable", status_code=404) from None
    live = next((s for s in await sites.sites(ctx, book_id) if s.revoked_at is None), None)
    if live is None:
        return SiteReply(live=False)
    chapters = live.manifest.get("chapters")
    return SiteReply(
        live=True,
        slug=live.slug,
        path=f"/v1/public/learning/{live.slug}",
        published_at=live.published_at,
        chapters=len(chapters) if isinstance(chapters, list) else 0,
    )


@router.get("/v1/learning/books/{book_id}/site/preview", openapi_extra=_RW, responses=_ERRORS)
async def preview_site(
    book_id: UUID,
    response: Response,
    principal: BrowserPrincipal,
    stores: Stores,
    notes: bool = False,
    figures: bool = False,
    map_mode: Annotated[MapMode, Query(alias="map")] = "none",
) -> PreviewReply:
    response.headers["Cache-Control"] = "no-store"
    content, sites, web, pictures = stores
    try:
        view = await preview(
            content,
            sites,
            principal.tenant(),
            book_id,
            Extras(notes, map_mode, figures),
            web,
            pictures,
        )
    except LearningNotFound:
        raise MantleError(ErrorCode.NOT_FOUND, "Site unavailable", status_code=404) from None
    except InvalidLearning as error:
        _refuse(error)
    except LearningConflict:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "Review chapter revisions", status_code=409
        ) from None
    return PreviewReply(manifest=view.manifest, preview_digest=view.digest)


@router.post("/v1/learning/books/{book_id}/site", openapi_extra=_RW, responses=_ERRORS)
async def publish_site(
    book_id: UUID, body: PublishBody, request: Request, principal: RecentPrincipal, stores: Stores
) -> SiteReply:
    content, sites, web, pictures = stores
    clock: Clock = request.app.state.learning_clock
    ids: IdSource = request.app.state.learning_ids
    try:
        live = await publish(
            content,
            sites,
            principal.tenant(),
            book_id,
            ids(),
            ids(),
            clock.now(),
            body.preview_digest,
            Extras(body.notes, body.map, body.figures),
            web,
            pictures,
        )
    except LearningNotFound:
        raise MantleError(ErrorCode.NOT_FOUND, "Site unavailable", status_code=404) from None
    except InvalidLearning as error:
        _refuse(error)
    except LearningConflict:
        raise MantleError(ErrorCode.STATE_CONFLICT, "Try again", status_code=409) from None
    chapters = live.manifest.get("chapters")
    return SiteReply(
        live=True,
        slug=live.slug,
        path=f"/v1/public/learning/{live.slug}",
        published_at=live.published_at,
        chapters=len(chapters) if isinstance(chapters, list) else 0,
    )


@router.post(
    "/v1/learning/books/{book_id}/site/export",
    openapi_extra=_RW,
    responses={**_ERRORS, 200: {"content": {"application/zip": {}}}},
    response_class=Response,
)
async def export_site(
    book_id: UUID, body: ReviewedBody, request: Request, principal: RecentPrincipal, stores: Stores
) -> Response:
    content, sites, web, pictures = stores
    clock: Clock = request.app.state.learning_clock
    try:
        seen = await reviewed(
            content,
            sites,
            principal.tenant(),
            book_id,
            body.preview_digest,
            Extras(body.notes, body.map, body.figures),
            web,
            pictures,
        )
    except LearningNotFound:
        raise MantleError(ErrorCode.NOT_FOUND, "Site unavailable", status_code=404) from None
    except InvalidLearning as error:
        _refuse(error)
    except LearningConflict:
        raise MantleError(ErrorCode.STATE_CONFLICT, "Preview again", status_code=409) from None
    archive = await asyncio.to_thread(static_site, seen.manifest, clock.now())
    return Response(
        archive,
        media_type="application/zip",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": 'attachment; filename="mantle-site.zip"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete(
    "/v1/learning/books/{book_id}/site", status_code=204, openapi_extra=_RW, responses=_ERRORS
)
async def take_down(
    book_id: UUID,
    slug: Annotated[str, Field(pattern=r"^[a-z0-9]{12,32}$")],
    request: Request,
    principal: RecentPrincipal,
    stores: Stores,
) -> Response:
    content, sites, web, pictures = stores
    clock: Clock = request.app.state.learning_clock
    ctx = principal.tenant()
    try:
        await content.get_book(ctx, book_id)
    except LearningNotFound:
        raise MantleError(ErrorCode.NOT_FOUND, "Site unavailable", status_code=404) from None
    if not await sites.revoke(ctx, book_id, clock.now(), expected_slug=slug):
        raise MantleError(ErrorCode.STATE_CONFLICT, "Site changed", status_code=409)
    return Response(status_code=204)


@router.get("/v1/public/learning/{slug}", include_in_schema=False)
async def read_public(
    slug: Annotated[str, Field(pattern=r"^[a-z0-9]{12,32}$")], request: Request
) -> Response:
    if not 12 <= len(slug) <= 32 or not slug.isalnum() or slug.lower() != slug:
        raise MantleError(ErrorCode.NOT_FOUND, "Site unavailable", status_code=404)
    found = await public_site(await identity_database(request), slug)
    if found is None:
        raise MantleError(ErrorCode.NOT_FOUND, "Site unavailable", status_code=404)
    headers = {
        "Cache-Control": "no-store",
        "Vary": "Accept",
        "X-Robots-Tag": "noindex",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; frame-ancestors 'none'",
        "X-Content-Type-Options": "nosniff",
    }
    if "text/html" in request.headers.get("accept", ""):
        return Response(public_page(*found), media_type="text/html", headers=headers)
    reply = PublicReply(manifest=found[0], published_at=found[1])
    return Response(
        reply.model_dump_json(),
        media_type="application/json",
        headers=headers,
    )
