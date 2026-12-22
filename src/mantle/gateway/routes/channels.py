"""Browser-only notification destinations and visible-session activity."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from mantle.attention.delivery import allowed
from mantle.attention.push import application_key
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.core.settings import Settings
from mantle.substrate.channels import PostgresChannelStore
from mantle.substrate.channels_protocol import (
    Channel,
    ChannelChange,
    ChannelChanged,
    ChannelLimit,
    ChannelMissing,
    ChannelStore,
    NewChannel,
    Proof,
    Schedule,
    Summary,
    target_host,
)
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.inbox_protocol import Model

from ..authentication import BrowserPrincipal, RecentPrincipal, identity_database

router = APIRouter(
    prefix="/v1/notification-channels",
    tags=["notifications"],
    responses={n: {"model": ErrorEnvelope} for n in (401, 403, 404, 409, 422, 429, 503)},
)
_READ = {"x-mantle-idempotent": False}
_WRITE = {**_READ, "x-mantle-step-up": True}


class ChannelList(Model):
    items: list[Channel]
    schedule: Schedule | None
    application_key: str | None
    smtp: bool
    relay: bool


@contextmanager
def errors() -> Iterator[None]:
    try:
        yield
    except ChannelMissing:
        raise MantleError(ErrorCode.NOT_FOUND, "Channel missing", status_code=404) from None
    except ChannelChanged:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "Channel or confirmation expired", status_code=409
        ) from None
    except ChannelLimit:
        raise MantleError(
            ErrorCode.RATE_LIMITED, "Channel limit reached", status_code=429
        ) from None


async def store(request: Request, response: Response) -> ChannelStore:
    response.headers["Cache-Control"] = "private, no-store"
    db = await identity_database(request)
    return PostgresChannelStore(db, PostgresEventLog(db, request.app.state.inbox_clock))


Repo = Annotated[ChannelStore, Depends(store)]


@router.get("", openapi_extra=_READ)
async def channels(request: Request, principal: BrowserPrincipal, repo: Repo) -> ChannelList:
    ctx = principal.tenant()
    config: Settings = request.app.state.channel_config
    site = config.public_url or ""
    return ChannelList(
        items=await repo.list_channels(ctx),
        schedule=await repo.schedule(ctx),
        application_key=application_key(request.app.state.secrets.data_key)
        if site.startswith("https://")
        else None,
        smtp=bool(config.smtp_host),
        relay=bool(allowed(config.notification_webhook_hosts)),
    )


@router.post("", status_code=201, openapi_extra=_WRITE)
async def add_channel(
    body: NewChannel, request: Request, principal: RecentPrincipal, repo: Repo
) -> Channel:
    config: Settings = request.app.state.channel_config
    if body.kind in ("qq", "webhook") and target_host(
        body.destination.address.get_secret_value()
    ) not in allowed(config.notification_webhook_hosts):
        raise MantleError(ErrorCode.FORBIDDEN, "Destination host disabled", status_code=403)
    if (body.kind == "email" and not config.smtp_host) or (
        body.kind == "web_push" and not (config.public_url or "").startswith("https://")
    ):
        raise MantleError(
            ErrorCode.SERVICE_UNAVAILABLE, "Transport not configured", status_code=503
        )
    with errors():
        return await repo.create(
            principal.tenant(),
            request.app.state.channel_ids(),
            body,
            request.app.state.inbox_clock.now(),
        )


@router.post("/activity", openapi_extra=_READ)
async def activity(
    request: Request, principal: BrowserPrincipal, repo: Repo, body: Schedule | None = None
) -> Summary | None:
    clock: Clock = request.app.state.inbox_clock
    ids: IdSource = request.app.state.channel_ids
    ctx = principal.tenant()
    return await repo.activity(ctx, clock.now(), ids(), settings=body, initialize=True)


@router.put("/schedule", openapi_extra=_READ)
async def schedule(
    body: Schedule, request: Request, principal: BrowserPrincipal, repo: Repo
) -> Schedule:
    await repo.activity(
        principal.tenant(),
        request.app.state.inbox_clock.now(),
        request.app.state.channel_ids(),
        settings=body,
    )
    return body


@router.post("/{channel_id}/verify", openapi_extra=_WRITE)
async def verify(
    channel_id: UUID, body: Proof, request: Request, principal: RecentPrincipal, repo: Repo
) -> Channel:
    with errors():
        row = await repo.verify(
            principal.tenant(),
            channel_id,
            body.code.get_secret_value(),
            request.app.state.inbox_clock.now(),
        )
    if not row:
        raise MantleError(ErrorCode.VALIDATION_FAILED, "Invalid confirmation", status_code=422)
    return row


@router.post("/{channel_id}/resend", openapi_extra=_WRITE)
async def resend(
    channel_id: UUID, request: Request, principal: RecentPrincipal, repo: Repo
) -> Channel:
    with errors():
        return await repo.resend(
            principal.tenant(), channel_id, request.app.state.inbox_clock.now()
        )


@router.post("/{channel_id}/test", status_code=202, openapi_extra=_READ)
async def send_test(
    channel_id: UUID, request: Request, principal: BrowserPrincipal, repo: Repo
) -> Channel:
    with errors():
        return await repo.test(
            principal.tenant(),
            channel_id,
            request.app.state.channel_ids(),
            request.app.state.inbox_clock.now(),
        )


@router.patch("/{channel_id}", openapi_extra=_WRITE)
async def change(
    channel_id: UUID, body: ChannelChange, principal: RecentPrincipal, repo: Repo
) -> Channel:
    with errors():
        return await repo.update(principal.tenant(), channel_id, body)


@router.delete("/{channel_id}", status_code=204, openapi_extra=_WRITE)
async def remove(
    channel_id: UUID, version: Annotated[int, Query(ge=1)], principal: RecentPrincipal, repo: Repo
) -> None:
    with errors():
        await repo.remove(principal.tenant(), channel_id, version)
