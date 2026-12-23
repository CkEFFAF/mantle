"""Background model fallbacks require consent and a committed bounded charge."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import count
from uuid import UUID

import pytest
from httpx2 import AsyncClient, MockTransport, Request, Response
from mantle_protocol.model_completion import LocalCompletionResult

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.models.adapters import adapter_for
from mantle.models.gateway import (
    Adapter,
    CatalogEntry,
    LocalBackgroundUnavailable,
    ModelRouter,
    RouteRequest,
)
from mantle.models.local_completion import LocalCandidate, LocalCompletion
from mantle.models.protocol import ModelMessage, ModelRequest, ProviderUnavailable
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.routing_fakes import InMemoryRoutingStore
from mantle.substrate.usage_fakes import InMemoryUsageStore
from mantle.substrate.usage_protocol import HostedTarget, LimitDraft, UsageEntry

OWNER = TenantContext(UUID(int=7))
ACCOUNT = UUID(int=8)
MODEL = "test-metered-text-2026-01-01"
TARGET = HostedTarget(ACCOUNT, MODEL)
MAXIMUM = 400_000
ROUTE = RouteRequest(
    "summarize",
    ModelRequest("", (ModelMessage("user", "私有正文"),), max_output_tokens=200),
    background=True,
)


class Harness:
    def __init__(self) -> None:
        self.clock = FakeClock(datetime(2026, 12, 1, 23, 59, tzinfo=UTC))
        self.usage = InMemoryUsageStore(InMemoryEventLog(self.clock))
        self.routing = InMemoryRoutingStore()
        self.requests: list[Request] = []
        self.local_online = False
        self.catalog = [
            CatalogEntry(
                ACCOUNT,
                "user",
                "openai",
                MODEL,
                {
                    "json": True,
                    "hosted_fallback": {"context_tokens": 199_900, "input_usd": 2, "output_usd": 1},
                },
                (),
                True,
                hosted_account_version=1,
            )
        ]
        self.sequence = count(100)
        self.response = {
            "id": "test-response",
            "model": MODEL,
            "service_tier": "default",
            "usage": {"prompt_tokens": 40, "completion_tokens": 30},
            "choices": [{"finish_reason": "stop", "message": {"content": "Hosted summary"}}],
        }
        self.pause: asyncio.Event | None = None
        self.dispatched = asyncio.Event()

    async def reply(self, request: Request) -> Response:
        self.requests.append(request)
        self.dispatched.set()
        if self.pause is not None:
            await self.pause.wait()
        return Response(200, json=self.response)

    async def opt_in(self) -> None:
        await self.usage.set_hosted_preference(OWNER, TARGET, 0, self.clock.now())

    def router(self) -> ModelRouter:
        async def catalog(ctx: TenantContext) -> list[CatalogEntry]:
            return self.catalog if ctx == OWNER else []

        async def local(_request: object) -> LocalCompletionResult:
            if not self.local_online:
                raise ProviderUnavailable
            return LocalCompletionResult(model="local-model", content="Local summary")

        async def devices(ctx: TenantContext, run_id: UUID | None) -> list[LocalCandidate]:
            return [LocalCandidate(UUID(int=10), "local-model", local)]

        @asynccontextmanager
        async def open_hosted(ctx: TenantContext, account: UUID) -> AsyncIterator[Adapter]:
            assert (ctx, account) == (OWNER, ACCOUNT)
            async with AsyncClient(transport=MockTransport(self.reply)) as client:
                yield adapter_for("openai", None, "fixture", client)

        @asynccontextmanager
        async def ordinary(ctx: TenantContext, account: UUID) -> AsyncIterator[Adapter]:
            pytest.fail("A background call opened an ordinary provider binding")
            yield

        return ModelRouter(
            clock=self.clock,
            routing=self.routing,
            usage=self.usage,
            catalog=catalog,
            open_account=ordinary,
            local_completion=LocalCompletion(devices, cpu_url=None, cpu_model=None),
            open_hosted=open_hosted,
            hosted_ids=lambda: UUID(int=next(self.sequence)),
        )


async def test_hosted_fallback_only_after_opt_in_and_unavailable_local_models() -> None:
    source = Harness()
    router = source.router()
    # A model chosen for chat says nothing about background work (0017 §2).
    await source.routing.put(
        OWNER, "chat", [{"model": MODEL, "account_id": str(ACCOUNT)}], None, source.clock.now()
    )
    with pytest.raises(LocalBackgroundUnavailable):
        await router.complete(OWNER, ROUTE)
    assert not source.requests
    assert await router.hosted_targets(OWNER) == [TARGET]
    assert await router.hosted_targets(TenantContext(UUID(int=780))) == []
    await source.opt_in()
    with pytest.raises(LocalBackgroundUnavailable):
        await router.complete(OWNER, replace(ROUTE, background=False))
    source.local_online = True
    assert (await router.complete(OWNER, ROUTE)).response.content == "Local summary"
    assert not source.requests
    source.local_online = False
    distilled = replace(
        ROUTE, profile="distill", request=replace(ROUTE.request, response_format="json_object")
    )
    summary = await router.complete(OWNER, distilled)
    assert (summary.account_id, summary.model, summary.response.content) == (
        ACCOUNT,
        MODEL,
        "Hosted summary",
    )
    (sent,) = source.requests
    payload = json.loads(sent.content)
    assert sent.url.host == "api.openai.com" and sent.url.path == "/v1/chat/completions"
    assert payload["messages"] == [{"role": "user", "content": "私有正文"}]
    assert payload["max_completion_tokens"] == 200 and payload["store"] is False
    assert payload["service_tier"] == "default" and "max_tokens" not in payload
    assert payload["response_format"] == {"type": "json_object"}
    assert await source.usage.hosted_spent(OWNER, source.clock.now().date()) == 110


async def test_hosted_pending_limit_is_shared_and_cancellation_keeps_reservation() -> None:
    source = Harness()
    await source.opt_in()
    source.pause = asyncio.Event()
    call = asyncio.create_task(source.router().complete(OWNER, ROUTE))
    try:
        await asyncio.wait_for(source.dispatched.wait(), timeout=2)
        with pytest.raises(LocalBackgroundUnavailable):
            await source.router().complete(OWNER, ROUTE)
        assert len(source.requests) == 1
    finally:
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
    assert await source.usage.hosted_spent(OWNER, source.clock.now().date()) == MAXIMUM
    with pytest.raises(LocalBackgroundUnavailable):
        await source.router().complete(OWNER, ROUTE)
    source.clock.advance(timedelta(minutes=1))
    source.pause.set()
    assert (await source.router().complete(OWNER, ROUTE)).model == MODEL
    assert await source.usage.hosted_spent(OWNER, source.clock.now().date()) == 110


@pytest.mark.parametrize(
    "patch",
    (
        {"usage": None},
        {"usage": {"prompt_tokens": 1, "completion_tokens": 201}},
        {"usage": {"prompt_tokens": 10, "completion_tokens": 20, "prompt_tokens_details": "bad"}},
    ),
)
async def test_unverified_metering_never_refunds_the_ceiling(patch) -> None:
    source = Harness()
    await source.opt_in()
    source.response.update(patch)
    with pytest.raises(LocalBackgroundUnavailable):
        await source.router().complete(OWNER, ROUTE)
    assert len(source.requests) == 1
    assert await source.usage.hosted_spent(OWNER, source.clock.now().date()) == MAXIMUM


@pytest.mark.parametrize(
    ("patch", "cost"),
    (
        ({"choices": ["not a completion"]}, 110),
        ({"choices": [{"message": {"content": "Missing finish reason"}}]}, 110),
        (
            {
                "choices": [{"message": {"content": None}, "finish_reason": "content_filter"}],
                "usage": {"prompt_tokens": 40, "completion_tokens": 0},
            },
            80,
        ),
    ),
)
async def test_unusable_completion_still_settles_verified_usage(patch, cost) -> None:
    source = Harness()
    await source.opt_in()
    source.response.update(patch)
    with pytest.raises(LocalBackgroundUnavailable):
        await source.router().complete(OWNER, ROUTE)
    assert len(source.requests) == 1
    assert await source.usage.hosted_spent(OWNER, source.clock.now().date()) == cost


async def test_hosted_provider_limit_waits_without_trying_another_route() -> None:
    source = Harness()
    await source.opt_in()
    now = source.clock.now()
    await source.usage.create_limit(
        OWNER,
        LimitDraft(
            UUID(int=873),
            "Fixture",
            {"model": MODEL},
            "day",
            Decimal(1),
            "requests",
            "switch",
            "chat",
        ),
        now,
    )
    await source.usage.record(OWNER, UsageEntry(now, ACCOUNT, "user", MODEL, "ok"))
    with pytest.raises(LocalBackgroundUnavailable):
        await source.router().complete(OWNER, ROUTE)
    assert not source.requests


async def test_disabled_or_unpriced_hosted_target_cannot_be_called() -> None:
    source = Harness()
    await source.opt_in()
    original = source.catalog[0]
    router = source.router()
    for unavailable in (
        replace(original, enabled=False),
        replace(original, hosted_account_version=None),
        replace(original, info={"json": True}),
    ):
        source.catalog[:] = [unavailable]
        assert await router.hosted_targets(OWNER) == []
        with pytest.raises(LocalBackgroundUnavailable):
            await router.complete(OWNER, ROUTE)
    assert not source.requests


async def test_unpinned_model_alias_is_rejected_before_dispatch() -> None:
    source = Harness()
    name = "test-metered-text"
    source.catalog[:] = [replace(source.catalog[0], model=name)]
    await source.usage.set_hosted_preference(
        OWNER, HostedTarget(ACCOUNT, name), 0, source.clock.now()
    )
    router = source.router()
    assert await router.hosted_targets(OWNER) == []
    with pytest.raises(LocalBackgroundUnavailable):
        await router.complete(OWNER, ROUTE)
    assert not source.requests
