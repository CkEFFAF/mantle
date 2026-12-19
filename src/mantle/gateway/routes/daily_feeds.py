"""Calendar subscription and import (m34 §3.2, §5.3; D-06).

The feed URL carries a random secret: calendar apps cannot send a session or a header. Only an
HMAC of the secret is stored, the secret is kept out of request paths and logs, creating or
rotating the link needs a recent password check, and revoking it stops it at once. The feed is
read-only and holds events and to-do deadlines, nothing from collections.
"""

import hmac
import secrets as random
from datetime import timedelta
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from starlette.types import ASGIApp, Receive, Scope, Send

from mantle.auth.principal import background_principal
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import KeyRing, MantleSecrets
from mantle.core.tenancy import TenantContext
from mantle.daily.ics import MAX_IMPORT_EVENTS, InvalidCalendar, build, parse
from mantle.substrate.auth import PostgresAccountStore
from mantle.substrate.calendar_feeds import PostgresFeedStore, feed_identity
from mantle.substrate.daily import PostgresPlannerStore
from mantle.substrate.daily_protocol import Event, InvalidPlannerValue, Source
from mantle.substrate.events import PostgresEventLog

from ..authentication import BrowserPrincipal, RecentPrincipal, identity_database

router = APIRouter(prefix="/v1/daily", tags=["daily"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication or recent confirmation required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Feed unavailable"},
    422: {"model": ErrorEnvelope, "description": "Invalid calendar"},
}
_PREFIX = "/v1/daily/feeds/"
_PAST, _AHEAD = timedelta(days=60), timedelta(days=366)


def _digest(key: bytes, feed_id: UUID, secret: str) -> bytes:
    return hmac.digest(key, b"mantle:calendar:v1:" + feed_id.bytes + secret.encode(), "sha256")


def _matches(ring: KeyRing, feed_id: UUID, secret: str, expected: bytes | None) -> bool:
    equal = False
    for key in ring.keys_by_id().values():
        equal |= hmac.compare_digest(
            _digest(key.get_secret_value(), feed_id, secret), expected or bytes(32)
        )
    return equal and expected is not None


class HideFeedSecret:
    """Keep the feed secret out of ASGI paths, redirects and request logs."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith(_PREFIX):
            feed, sep, rest = scope["path"][len(_PREFIX) :].partition("/")
            if sep and rest.endswith(".ics"):
                scope["mantle.feed"] = SecretStr(rest[:-4])
                path = f"{_PREFIX}{feed}/hidden.ics"
                scope["path"] = path
                scope["raw_path"] = path.encode()
        await self.app(scope, receive, send)


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FeedReply(_Body):
    active: bool
    created_at: str | None = None
    last_used_at: str | None = None
    url: str | None = None
    """Only in the reply that creates the link; it is never shown again."""


class ImportBody(_Body):
    ics: str = Field(min_length=1, max_length=2_000_000)
    tz: str = Field(default="UTC", max_length=64)


class ImportReply(_Body):
    imported: int
    skipped: int
    recurring: int


def _zone(tz: str | None) -> str:
    try:
        ZoneInfo(tz or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC"
    return tz or "UTC"


async def _account_zone(request: Request, ctx: TenantContext, clock: Clock) -> str:
    database = await identity_database(request)
    profile = await PostgresAccountStore(database, PostgresEventLog(database, clock)).profile(
        ctx.user_id
    )
    return _zone(profile.time_zone if profile else None)


def _ring(request: Request) -> KeyRing | None:
    keys: MantleSecrets | None = getattr(request.app.state, "secrets", None)
    return keys.token_hmac_key if keys is not None else None


@router.get("/calendar-feed", openapi_extra={"x-mantle-idempotent": False}, responses=_ERRORS)
async def feed_status(request: Request, principal: BrowserPrincipal) -> FeedReply:
    found = await PostgresFeedStore(await identity_database(request)).active(principal.tenant())
    if found is None:
        return FeedReply(active=False)
    return FeedReply(
        active=True,
        created_at=found.created_at.isoformat(),
        last_used_at=found.last_used_at.isoformat() if found.last_used_at else None,
    )


@router.post("/calendar-feed", openapi_extra={"x-mantle-idempotent": False}, responses=_ERRORS)
async def create_feed(request: Request, principal: RecentPrincipal) -> Response:
    ring = _ring(request)
    if ring is None:
        raise MantleError(ErrorCode.SERVICE_UNAVAILABLE, "Feeds unavailable", status_code=503)
    ids: IdSource = request.app.state.daily_ids
    clock: Clock = request.app.state.daily_clock
    feed_id, secret = ids(), "mtl_cal_" + random.token_urlsafe(32)
    feed = await PostgresFeedStore(await identity_database(request)).rotate(
        principal.tenant(),
        feed_id,
        _digest(ring.active.get_secret_value(), feed_id, secret),
        clock.now(),
    )
    base = request.app.state.daily_public_url or str(request.base_url).rstrip("/")
    reply = FeedReply(
        active=True,
        created_at=feed.created_at.isoformat(),
        url=f"{base}{_PREFIX}{feed_id}/{secret}.ics",
    )
    return Response(
        reply.model_dump_json(),
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


@router.delete(
    "/calendar-feed",
    status_code=204,
    openapi_extra={"x-mantle-idempotent": False},
    responses=_ERRORS,
)
async def revoke_feed(request: Request, principal: RecentPrincipal) -> Response:
    clock: Clock = request.app.state.daily_clock
    await PostgresFeedStore(await identity_database(request)).revoke(
        principal.tenant(), clock.now()
    )
    return Response(status_code=204)


@router.get("/feeds/{feed_id}/hidden.ics", include_in_schema=False)
async def calendar_feed(feed_id: UUID, request: Request) -> Response:
    missing = MantleError(ErrorCode.NOT_FOUND, "Feed unavailable", status_code=404)
    value: SecretStr | None = request.scope.get("mantle.feed")
    ring = _ring(request)
    if value is None or ring is None or len(value.get_secret_value()) > 128:
        raise missing
    database = await identity_database(request)
    found = await feed_identity(database, feed_id)
    if not _matches(ring, feed_id, value.get_secret_value(), found[1] if found else None):
        raise missing
    assert found is not None
    ctx = background_principal(found[0]).tenant()
    clock: Clock = request.app.state.daily_clock
    now = clock.now()
    planner = PostgresPlannerStore(database)
    events = await planner.events_between(ctx, now - _PAST, now + _AHEAD)
    todos = await planner.todos(ctx, states=("open",), due_before=now + _AHEAD, limit=500)
    zone = await _account_zone(request, ctx, clock)
    await PostgresFeedStore(database).touch(ctx, feed_id, now)
    body = build(events, todos, name="Mantle 日程", now=now, zone=zone)
    return Response(
        body,
        media_type="text/calendar; charset=utf-8",
        headers={
            "Cache-Control": "private, max-age=300",
            "Content-Disposition": "inline; filename=mantle.ics",
        },
    )


@router.post(
    "/calendar/import",
    status_code=201,
    openapi_extra={"x-mantle-idempotent": False},
    responses=_ERRORS,
)
async def import_calendar(
    body: ImportBody, request: Request, principal: BrowserPrincipal
) -> ImportReply:
    ctx = principal.tenant()
    zone = _zone(body.tz)
    try:
        found = parse(body.ics, zone)
    except InvalidCalendar:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED,
            f"Not an iCalendar file (or more than {MAX_IMPORT_EVENTS} events)",
            status_code=422,
        ) from None
    planner = PostgresPlannerStore(await identity_database(request))
    clock: Clock = request.app.state.daily_clock
    ids: IdSource = request.app.state.daily_ids
    now = clock.now()
    seen: set[str] = set()
    if found:
        first = min(i.starts_at for i in found) - timedelta(days=1)
        last = max(i.starts_at for i in found) + timedelta(days=2)
        for existing in await planner.events_between(ctx, first, last):
            if existing.source.kind == "import" and existing.source.note:
                seen.add(existing.source.note)
    imported = skipped = recurring = 0
    for item in found:
        key = f"ics:{item.uid}" if item.uid else None
        if key is not None and key in seen:
            skipped += 1
            continue
        event = Event(
            ids(),
            item.title,
            item.starts_at,
            item.ends_at,
            item.all_day,
            "life" if item.all_day else "meet",
            item.location,
            (),
            Source("import", None, key),
        )
        try:
            await planner.save_event(ctx, event, now)
        except InvalidPlannerValue:
            skipped += 1
            continue
        if key is not None:
            seen.add(key)
        imported += 1
        recurring += int(item.recurring)
    return ImportReply(imported=imported, skipped=skipped, recurring=recurring)
