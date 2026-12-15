"""A short, supervised execution on a shared device, bound to one confirmed grant."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from uuid import UUID

from mantle_protocol import ResultPayload
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.substrate.shares_protocol import SharedGrant, SharingStore, can_run_guest

from .links import DeviceLinks, DeviceUnavailable
from .sharing import unavailable_share

POLL_SECONDS = 0.5


class GuestResult(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    exit_code: int = Field(ge=-1, le=255)
    output: str = Field(max_length=32768)

    @field_validator("output")
    @classmethod
    def limit_bytes(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 32768:
            raise ValueError("Guest output is limited to 32 KiB")
        return value


def _offline() -> MantleError:
    return MantleError(ErrorCode.DEVICE_UNAVAILABLE, "Guest sandbox unavailable", status_code=503)


class GuestRunner:
    def __init__(
        self, store: SharingStore, links: DeviceLinks | None, clock: Clock, ids: IdSource
    ) -> None:
        self._store = store
        self._links = links
        self._clock = clock
        self._ids = ids

    async def _grant(
        self, ctx: TenantContext, device: UUID, key: UUID | None = None
    ) -> SharedGrant:
        for item in await self._store.grants(ctx, device):
            if item.grantee_id != ctx.user_id or item.device_id != device:
                continue
            now = self._clock.now()
            if key is not None and item.id != key:
                continue
            if not can_run_guest(item, now):
                if key is not None:
                    return item
                continue
            visible = await self._store.shared_devices(ctx, now, device_id=device, limit=1)
            if any(d.id == device and d.owner_id == item.owner_id for d in visible):
                return item
            raise unavailable_share()
        raise unavailable_share()

    async def run(
        self,
        ctx: TenantContext,
        device: UUID,
        text: str,
        seconds: int,
        disconnected: Callable[[], Awaitable[bool]],
    ) -> GuestResult:
        grant = await self._grant(ctx, device)
        links = self._links
        if not links or "guest.v1" not in (links.online(grant.owner_id, device) or ()):
            raise _offline()
        job = self._ids()
        if not await self._store.guest_job(
            ctx, device, grant.id, job, "started", self._clock.now()
        ):
            raise unavailable_share()
        closed = False
        try:
            if await disconnected() or not can_run_guest(
                await self._grant(ctx, device, grant.id), self._clock.now()
            ):
                raise unavailable_share()
            result = await self._wait(ctx, links, grant, job, text, seconds, disconnected)
            if not result.ok:
                raise DeviceUnavailable("Guest job failed")
            value = GuestResult.model_validate(result.data)
            closed = await self._store.guest_job(
                ctx, device, grant.id, job, "finished", self._clock.now()
            )
            if not closed:
                raise unavailable_share()
            return value
        except (DeviceUnavailable, TimeoutError, ValidationError):
            closed = await self._store.guest_job(
                ctx, device, grant.id, job, "failed", self._clock.now()
            )
            raise _offline() from None
        finally:
            if not closed:
                await self._store.guest_job(
                    ctx, device, grant.id, job, "cancelled", self._clock.now()
                )

    async def _wait(
        self,
        ctx: TenantContext,
        links: DeviceLinks,
        grant: SharedGrant,
        job: UUID,
        text: str,
        seconds: int,
        disconnected: Callable[[], Awaitable[bool]],
    ) -> ResultPayload:
        device = grant.device_id
        call = asyncio.create_task(
            links.invoke(
                grant.owner_id,
                device,
                "guest.job",
                {"job_id": str(job), "input": text, "timeout_s": seconds},
                run_id=job,
                timeout_s=seconds + 10,
            )
        )
        try:
            while not call.done():
                await asyncio.wait([call], timeout=POLL_SECONDS)
                if await disconnected():
                    raise unavailable_share()
                current = await self._grant(ctx, device, grant.id)
                now = self._clock.now()
                if can_run_guest(current, now):
                    continue
                # Allow the existing process to wind down. No new job and no
                # output to the guest after revocation, even if it exits cleanly.
                if current.status(now) == "revoking" and current.revoked_at and not call.done():
                    until = current.revoked_at + timedelta(seconds=current.grace_seconds)
                    if current.ends_at:
                        until = min(until, current.ends_at)
                    remaining = min((until - now).total_seconds(), float(seconds))
                    if remaining > 0:
                        try:
                            async with asyncio.timeout(remaining):
                                signalled = await links.invoke(
                                    grant.owner_id,
                                    device,
                                    "guest.finish",
                                    {"job_id": str(job)},
                                    run_id=job,
                                    timeout_s=min(5, remaining),
                                )
                                if (
                                    signalled.ok
                                    and isinstance(signalled.data, dict)
                                    and signalled.data.get("signalled") is True
                                ):
                                    await asyncio.shield(call)
                        except (DeviceUnavailable, TimeoutError):
                            pass
                raise unavailable_share()
            return await call
        finally:
            if not call.done():
                call.cancel()
            await asyncio.gather(call, return_exceptions=True)
