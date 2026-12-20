"""Public learning sites over HTTP (m31 §4.14; L-12).

Publishing and taking down need a recent password check; the public read needs no session and
returns only the snapshot (finalized chapters, no node ids, unsourced sentences excluded).
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.learning.sites import preview, publish
from mantle.substrate.learning_content import PostgresContentStore
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict, LearningNotFound
from mantle.substrate.learning_sites import PostgresSiteStore, public_site

from ..authentication import BrowserPrincipal, RecentPrincipal, identity_database
from .learning_site_html import public_page

router = APIRouter(tags=["learning"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication or recent confirmation required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Site unavailable"},
    409: {"model": ErrorEnvelope, "description": "Preview has changed"},
    422: {"model": ErrorEnvelope, "description": "No finalized chapters to publish"},
}
_RW = {"x-mantle-idempotent": False}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PublishBody(_Body):
    keep_unsourced: Literal[False] = False
    preview_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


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


async def _stores(request: Request) -> tuple[PostgresContentStore, PostgresSiteStore]:
    database = await identity_database(request)
    return PostgresContentStore(database), PostgresSiteStore(database)


Stores = Annotated[tuple[PostgresContentStore, PostgresSiteStore], Depends(_stores)]


@router.get("/v1/learning/books/{book_id}/site", openapi_extra=_RW, responses=_ERRORS)
async def site_status(
    book_id: UUID, response: Response, principal: BrowserPrincipal, stores: Stores
) -> SiteReply:
    response.headers["Cache-Control"] = "no-store"
    content, sites = stores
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
    book_id: UUID, response: Response, principal: BrowserPrincipal, stores: Stores
) -> PreviewReply:
    response.headers["Cache-Control"] = "no-store"
    try:
        view = await preview(*stores, principal.tenant(), book_id)
    except LearningNotFound:
        raise MantleError(ErrorCode.NOT_FOUND, "Site unavailable", status_code=404) from None
    except InvalidLearning:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "No finalized chapters to publish", status_code=422
        ) from None
    except LearningConflict:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "Review chapter revisions", status_code=409
        ) from None
    return PreviewReply(manifest=view.manifest, preview_digest=view.digest)


@router.post("/v1/learning/books/{book_id}/site", openapi_extra=_RW, responses=_ERRORS)
async def publish_site(
    book_id: UUID, body: PublishBody, request: Request, principal: RecentPrincipal, stores: Stores
) -> SiteReply:
    content, sites = stores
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
        )
    except LearningNotFound:
        raise MantleError(ErrorCode.NOT_FOUND, "Site unavailable", status_code=404) from None
    except InvalidLearning:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "No finalized chapters to publish", status_code=422
        ) from None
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
    content, sites = stores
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
        "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'",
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
