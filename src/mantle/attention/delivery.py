"""Generic alerts only. Transport errors never propagate request text or addresses."""

import asyncio
import hmac
import ipaddress
import json
import socket
from collections.abc import Awaitable, Callable
from datetime import datetime

import httpx2

from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext
from mantle.substrate.channels_protocol import (
    MORNING,
    SEND,
    ChannelStore,
    Outgoing,
    Summary,
    push_host,
    target_host,
)
from mantle.substrate.jobs_protocol import Job

from .push import push_request

type Mail = Callable[[str, str], Awaitable[None]]
type Post = Callable[[str, dict[str, str], bytes], Awaitable[tuple[int, bytes]]]


class DeliveryFailure(Exception):
    pass


class Rejected(DeliveryFailure):
    pass


def allowed(hosts: str) -> set[str]:
    return {h.strip().lower() for h in hosts.split(",") if h.strip()}


async def post(url: str, headers: dict[str, str], content: bytes) -> tuple[int, bytes]:
    # Resolve once and pin a public IP while retaining SNI and certificate checks.
    # The low-level transport avoids logging URLs containing chat credentials.
    host = target_host(url)
    addresses = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses:
        raise DeliveryFailure
    for *_, address in addresses:
        ip = ipaddress.ip_address(str(address[0]))
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise Rejected
    request = httpx2.Request(
        "POST",
        httpx2.URL(url).copy_with(host=str(addresses[0][4][0])),
        headers={**headers, "Host": host, "Accept-Encoding": "identity"},
        extensions={
            "sni_hostname": host,
            "timeout": {"connect": 5, "read": 5, "write": 5, "pool": 5},
        },
        content=content,
    )
    async with httpx2.AsyncHTTPTransport(trust_env=False) as transport:
        response = await transport.handle_async_request(request)
        try:
            data = bytearray()
            async for chunk in response.aiter_raw():
                if len(data) + len(chunk) > 65536:
                    raise DeliveryFailure
                data.extend(chunk)
            return response.status_code, bytes(data)
        finally:
            await response.aclose()


def render(item: Outgoing, site: str) -> tuple[str, str]:
    if item.code:
        return "Mantle verification code / 验证码 " + item.code, "/inbox"
    if item.test:
        return "Mantle · 测试通知，这个通道可以正常收到消息。", "/inbox"
    notice = item.notice
    if not notice:
        raise Rejected
    path = "/inbox"
    if notice.kind == "approval.requested" and notice.source.approval_id:
        path = f"/approvals?focus={notice.source.approval_id}"
    text = "Mantle · " + notice.kind
    if notice.kind == "digest.ready":
        digest = Summary.model_validate_json(notice.body)
        text = (
            f"Mantle · 完成 {digest.completed} · 失败 {digest.failed} · 待处理 {digest.questions}"
            f" · 请求 {digest.requests} · 词元 {digest.tokens}"
        )
    return text + ("\n" + site + path if site else ""), path


class Dispatcher:
    def __init__(
        self, ring: KeyRing, site: str, hosts: str, mail: Mail | None, *, transport: Post = post
    ):
        self.ring = ring
        self.site = site.rstrip("/")
        self.hosts = allowed(hosts)
        self.mail = mail
        self.transport = transport

    async def send(self, item: Outgoing, now: datetime, delivery_id: str) -> None:
        dest = item.destination
        kind = item.channel.kind
        addr = dest.address.get_secret_value()
        token = dest.token.get_secret_value() if dest.token else ""
        text, path = render(item, self.site)
        if kind == "email":
            if not self.mail:
                raise Rejected
            await self.mail(addr, text)
            return
        headers = {"Content-Type": "application/json", "Idempotency-Key": delivery_id}
        if kind == "telegram":
            url = "https://api.telegram.org/bot" + token + "/sendMessage"
            body = json.dumps(
                {"chat_id": addr, "text": text, "link_preview_options": {"is_disabled": True}}
            ).encode()
        elif kind == "web_push":
            if not push_host(target_host(addr)):
                raise Rejected
            url = addr
            headers, body = push_request(
                self.ring, dest, now, self.site, json.dumps({"text": text, "path": path}).encode()
            )
        else:
            if target_host(addr) not in self.hosts:
                raise Rejected
            url = addr
            if kind == "webhook":
                body = json.dumps(
                    {"text": text, "delivery": delivery_id, "time": int(now.timestamp())},
                    separators=(",", ":"),
                ).encode()
                headers["X-Mantle-Signature"] = (
                    "sha256=" + hmac.digest(token.encode(), body, "sha256").hex()
                )
            else:
                if not dest.recipient:
                    raise Rejected
                headers["Authorization"] = "Bearer " + token
                body = json.dumps(
                    {
                        "user_id": int(dest.recipient.get_secret_value()),
                        "message": text,
                        "auto_escape": True,
                    }
                ).encode()
        status, response = await self.transport(url, headers, body)
        if status in (408, 425, 429) or status >= 500:
            raise DeliveryFailure
        if status < 200 or status >= 300:
            raise Rejected
        if kind in ("telegram", "qq"):
            reply = json.loads(response)
            if not isinstance(reply, dict):
                raise DeliveryFailure
            if kind == "telegram" and reply.get("ok") is not True:
                raise DeliveryFailure
            if kind == "qq" and (reply.get("status") != "ok" or reply.get("retcode") != 0):
                raise DeliveryFailure


class DeliveryService:
    def __init__(self, store: ChannelStore, dispatcher: Dispatcher, clock: Clock, ids: IdSource):
        self.store = store
        self.dispatcher = dispatcher
        self.clock = clock
        self.ids = ids

    async def consume(self, ctx: TenantContext, job: Job) -> None:
        if ctx.user_id != job.owner_id or job.kind not in (MORNING, SEND):
            raise ValueError("Wrong delivery")
        now = self.clock.now()
        if job.kind == MORNING:
            await self.store.activity(ctx, now, self.ids(), job=job)
            return
        item = await self.store.prepare(ctx, job, now)
        if item is None:
            return
        try:
            async with asyncio.timeout(13):
                delivery = job.payload.get("delivery", str(job.id))
                await self.dispatcher.send(item, now, f"mantle-{delivery}")
        except Rejected:
            await self.store.finish(ctx, job, "failed", self.clock.now())
        except Exception:
            retry = job.attempts < job.max_attempts
            await self.store.finish(ctx, job, "retrying" if retry else "failed", self.clock.now())
            raise DeliveryFailure from None
        else:
            await self.store.finish(ctx, job, "sent", self.clock.now())
