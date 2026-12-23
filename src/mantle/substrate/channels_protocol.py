"""Owner-scoped channels. No secret is part of a reply, event or queued job."""

import base64
import hmac
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol, Self
from urllib.parse import urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, StrictBool, model_validator

from mantle.core.tenancy import TenantContext

from .inbox_protocol import PRIORITIES, Model, Notice, NoticeKind, WorkspaceNotifications
from .jobs_protocol import Job, JobDraft

SEND = "notification.send"
MORNING = "notification.morning"
type Transport = Literal["email", "web_push", "telegram", "qq", "webhook"]
type Minimum = Literal["normal", "high", "urgent"]
type Result = Literal["sent", "retrying", "failed"]


class ChannelMissing(Exception):
    pass


class ChannelChanged(Exception):
    pass


class ChannelLimit(Exception):
    pass


def push_host(host: str) -> bool:
    return host in {
        "fcm.googleapis.com",
        "updates.push.services.mozilla.com",
        "web.push.apple.com",
        "push.services.mozilla.com",
    } or host.endswith((".notify.windows.com", ".push.apple.com"))


def target_host(url: str) -> str:
    if not url.isascii() or any(ord(c) <= 32 or ord(c) == 127 or c == "\\" for c in url):
        raise ValueError("Invalid URL")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.fragment
        or parsed.port not in (443, None)
        or "%" in parsed.netloc
    ):
        raise ValueError("Expected a secure destination")
    return parsed.hostname


class ChannelTarget(Model):
    vapid_kid: SecretStr | None = Field(default=None, repr=False)
    address: SecretStr = Field(min_length=1, max_length=3072, repr=False)
    token: SecretStr | None = Field(default=None, max_length=512, repr=False)
    recipient: SecretStr | None = Field(default=None, max_length=24, repr=False)
    p256dh: SecretStr | None = Field(default=None, max_length=100, repr=False)
    auth: SecretStr | None = Field(default=None, max_length=32, repr=False)

    def encode(self) -> bytes:
        return json.dumps(
            {k: v.get_secret_value() for k, v in self if isinstance(v, SecretStr)},
            separators=(",", ":"),
        ).encode()


class NewChannel(Model):
    kind: Transport
    name: str = Field(min_length=1, max_length=60)
    minimum: Minimum = "normal"
    destination: ChannelTarget = Field(repr=False)

    @model_validator(mode="after")
    def valid(self) -> Self:
        import re

        from cryptography.hazmat.primitives.asymmetric import ec

        d = self.destination
        addr = d.address.get_secret_value()
        token = d.token.get_secret_value() if d.token else ""
        if not self.name.strip() or any(ord(c) < 32 for c in self.name + addr + token):
            raise ValueError("Invalid name or address")
        extras = {k for k, v in d if v is not None and k != "address"}
        if self.kind == "email":
            if (
                extras
                or len(addr) > 254
                or not re.fullmatch(r"[a-zA-Z0-9._%+!-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,63}", addr)
            ):
                raise ValueError("Invalid email address")
        elif self.kind == "telegram":
            if (
                extras != {"token"}
                or not re.fullmatch(r"[1-9][0-9]{0,18}", addr)
                or not re.fullmatch(r"[0-9]{5,20}:[a-zA-Z0-9_-]{20,128}", token)
            ):
                raise ValueError("Expected a private chat and bot token")
        elif self.kind == "web_push":
            if (
                not push_host(target_host(addr))
                or extras != {"auth", "p256dh"}
                or not d.auth
                or not d.p256dh
            ):
                raise ValueError("Invalid push subscription")
            key = decode64(d.p256dh.get_secret_value())
            if len(decode64(d.auth.get_secret_value())) != 16 or len(key) != 65:
                raise ValueError("Invalid push keys")
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), key)
        else:
            target_host(addr)
            if not re.fullmatch(r"[!-~]{16,512}", token):
                raise ValueError("Expected an access or signing key")
            if self.kind == "webhook" and extras != {"token"}:
                raise ValueError("Unexpected field")
            if self.kind == "qq" and (
                extras != {"token", "recipient"}
                or not d.recipient
                or not re.fullmatch(r"[1-9][0-9]{4,11}", d.recipient.get_secret_value())
                or urlsplit(addr).path != "/send_private_msg"
            ):
                raise ValueError("Expected a private QQ recipient and OneBot endpoint")
        return self


def decode64(value: str) -> bytes:
    return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)


class ChannelChange(Model):
    version: int = Field(ge=1, strict=True)
    enabled: StrictBool
    minimum: Minimum
    kinds: tuple[NoticeKind, ...] | None = Field(default=None, min_length=1, max_length=32)
    """Which events go to this channel. ``None`` sends them all."""


class Proof(Model):
    code: SecretStr = Field(min_length=8, max_length=8, repr=False)


class Channel(Model):
    id: UUID
    kind: Transport
    name: str
    minimum: Minimum
    enabled: bool
    verified_at: datetime | None
    version: int
    requested_at: datetime
    last_result: Result | None
    last_attempt: datetime | None
    kinds: tuple[NoticeKind, ...] | None = None


@dataclass(frozen=True, slots=True)
class ExternalRoute:
    """Intersect the workspace destination IDs with Bot kinds and verified user channels."""

    workspace: WorkspaceNotifications = WorkspaceNotifications()
    kinds: frozenset[str] | None = None

    def allows(self, channel: Channel, notice: Notice) -> bool:
        ids = self.workspace.channels
        return (
            channel.enabled
            and channel.verified_at is not None
            and PRIORITIES.index(notice.priority) >= PRIORITIES.index(channel.minimum)
            and (channel.kinds is None or notice.kind in channel.kinds)
            and (self.kinds is None or channel.kind in self.kinds)
            and (ids is None or str(channel.id) in ids)
        )


class Schedule(Model):
    zone: str = Field(max_length=80, pattern=r"^[a-zA-Z0-9_+/-]+$")
    hour: int = Field(ge=0, le=23, strict=True)
    away_hours: int = Field(ge=1, le=168, strict=True)

    @model_validator(mode="after")
    def check(self) -> Self:
        try:
            ZoneInfo(self.zone)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("Invalid time zone") from None
        return self

    def next(self, now: datetime) -> datetime:
        local = now.astimezone(ZoneInfo(self.zone))
        # Run once across a repeated hour, and after the gap on a spring transition.
        for n in (0, 1, 2):
            wall = (local + timedelta(days=n)).replace(
                hour=self.hour, minute=0, second=0, microsecond=0, fold=0
            )
            due = max(wall.astimezone(UTC), wall.replace(fold=1).astimezone(UTC))
            if due > now:
                return due
        raise ValueError("No next digest")


class Summary(Model):
    since: datetime
    until: datetime
    completed: int
    failed: int
    questions: int
    learning_due: int = Field(default=0, ge=0)
    requests: int
    tokens: int


@dataclass(frozen=True, slots=True)
class Outgoing:
    channel: Channel
    destination: ChannelTarget = field(repr=False)
    code: str | None = field(default=None, repr=False)
    notice: Notice | None = field(default=None, repr=False)
    test: bool = False


def proof(key: bytes, owner: UUID, channel: UUID, generation: int) -> str:
    digest = hmac.digest(
        key, b"proof-v1" + owner.bytes + channel.bytes + generation.to_bytes(8), "sha256"
    )
    return f"{int.from_bytes(digest[:8]) % 100000000:08d}"


def send_job(owner: UUID, row: Channel, now: datetime, notice: UUID | None = None) -> JobDraft:
    payload = {"channel": str(row.id), "version": str(row.version)}
    if notice:
        payload["notice"] = str(notice)
    return JobDraft(
        "interactive",
        SEND,
        now,
        f"send:{owner}:{row.id}:{row.version}:{notice or 'verify'}",
        owner,
        payload,
        max_attempts=5,
    )


def trial_job(owner: UUID, row: Channel, now: datetime, attempt: UUID) -> JobDraft:
    """One try: the person is watching, so a late repeat would only confuse."""
    return JobDraft(
        "interactive",
        SEND,
        now,
        f"send-test:{owner}:{attempt}",
        owner,
        {"channel": str(row.id), "version": str(row.version), "test": str(attempt)},
        max_attempts=1,
    )


def digest_job(owner: UUID, due: datetime) -> JobDraft:
    stamp = str(int(due.timestamp()))
    return JobDraft("background", MORNING, due, f"morning:{owner}:{stamp}", owner, {"due": stamp})


class ChannelStore(Protocol):
    async def list_channels(self, ctx: TenantContext) -> list[Channel]:
        raise NotImplementedError

    async def create(
        self, ctx: TenantContext, key: UUID, body: NewChannel, now: datetime
    ) -> Channel:
        raise NotImplementedError

    async def verify(
        self, ctx: TenantContext, key: UUID, code: str, now: datetime
    ) -> Channel | None:
        raise NotImplementedError

    async def resend(self, ctx: TenantContext, key: UUID, now: datetime) -> Channel:
        raise NotImplementedError

    async def test(self, ctx: TenantContext, key: UUID, attempt: UUID, now: datetime) -> Channel:
        """Queue one test message. The channel's result says how it went."""
        raise NotImplementedError

    async def update(self, ctx: TenantContext, key: UUID, body: ChannelChange) -> Channel:
        raise NotImplementedError

    async def remove(self, ctx: TenantContext, key: UUID, version: int) -> None:
        raise NotImplementedError

    async def prepare(self, ctx: TenantContext, job: Job, now: datetime) -> Outgoing | None:
        raise NotImplementedError

    async def finish(self, ctx: TenantContext, job: Job, result: Result, now: datetime) -> None:
        raise NotImplementedError

    async def schedule(self, ctx: TenantContext) -> Schedule | None:
        raise NotImplementedError

    async def activity(
        self,
        ctx: TenantContext,
        now: datetime,
        key: UUID,
        *,
        settings: Schedule | None = None,
        job: Job | None = None,
        initialize: bool = False,
    ) -> Summary | None:
        raise NotImplementedError
