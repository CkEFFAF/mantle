"""Route model calls through bindings against the provider simulator, with fake stores."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import cast
from uuid import UUID

import pytest
from httpx2 import ASGITransport, AsyncClient, MockTransport, Response
from mantle_protocol.model_completion import LocalCompletionResult, model_id_feature

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.gateway.model_router import RouterCaller
from mantle.models.adapters import OpenAICompatibleAdapter, adapter_for
from mantle.models.gateway import (
    Adapter,
    Attempt,
    Attribution,
    BackgroundState,
    CatalogEntry,
    LimitReached,
    LocalBackgroundUnavailable,
    ModelRouter,
    NoRouteAvailable,
    RouteDelta,
    RoutedResponse,
    RouteRequest,
)
from mantle.models.health import HealthBoard
from mantle.models.local_completion import LOCAL_CPU_ACCOUNT, LocalCandidate, LocalCompletion
from mantle.models.protocol import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ProviderAuthError,
    ProviderRequestError,
    ProviderUnavailable,
    RateLimits,
    ToolSpec,
)
from mantle.runtime.model import Message, ModelCall, ModelUnavailable
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.routing_fakes import InMemoryRoutingStore
from mantle.substrate.usage_fakes import InMemoryUsageStore
from mantle.substrate.usage_protocol import LimitDraft, QuotaWindow, UsageEntry, WorkflowBudget
from sim.provider import app as provider_app

ALICE = TenantContext(UUID(int=2801))
OPENAI = UUID(int=2810)
DEEPSEEK = UUID(int=2811)
MONDAY_NOON = datetime(2026, 11, 2, 12, tzinfo=UTC)
USD = [{"from": "2026-01-01T00:00:00Z", "currency": "usd", "input": "1", "output": "2"}]
CNY = [
    {
        "from": "2026-01-01T00:00:00Z",
        "currency": "cny",
        "input": "2",
        "output": "8",
        "off_peak_factor": "0.5",
    }
]
BASES = {OPENAI: ("openai_compat", "http://sim/v1"), DEEPSEEK: ("deepseek", "http://sim")}


def _entry(account: UUID, model: str, *, enabled: bool = True, **info: bool) -> CatalogEntry:
    adapter = BASES[account][0]
    return CatalogEntry(
        account,
        "user",
        adapter,
        model,
        {"tools": True, "json": True, **info},
        USD if account == OPENAI else CNY,
        enabled,
    )


@dataclass(slots=True)
class World:
    router: ModelRouter
    clock: FakeClock
    usage: InMemoryUsageStore
    routing: InMemoryRoutingStore
    catalog: list[CatalogEntry]
    opened: list[UUID]


@pytest.fixture
async def world() -> AsyncIterator[World]:
    clock = FakeClock(MONDAY_NOON)
    usage = InMemoryUsageStore(InMemoryEventLog(clock))
    routing = InMemoryRoutingStore()
    catalog = [
        _entry(OPENAI, "sim-chat"),
        _entry(OPENAI, "sim-rate-limited"),
        _entry(OPENAI, "sim-unavailable"),
        _entry(DEEPSEEK, "sim-chat", tools=False),
    ]
    opened: list[UUID] = []

    async def sleep(seconds: float) -> None:
        clock.advance(timedelta(seconds=seconds))

    async with AsyncClient(transport=ASGITransport(app=provider_app)) as http:

        async def list_catalog(ctx: TenantContext) -> list[CatalogEntry]:
            return list(catalog)

        @asynccontextmanager
        async def open_account(ctx: TenantContext, account: UUID) -> AsyncIterator[Adapter]:
            opened.append(account)
            adapter, base = BASES[account]
            yield adapter_for(adapter, base, "synthetic-test-credential", http)

        router = ModelRouter(
            clock=clock,
            routing=routing,
            usage=usage,
            catalog=list_catalog,
            open_account=open_account,
            health=HealthBoard(clock, sleep=sleep),
        )
        yield World(router, clock, usage, routing, catalog, opened)


def _route(profile: str = "chat", **changes: object) -> RouteRequest:
    request = ModelRequest("", (ModelMessage("user", "What is on my list today?"),))
    return replace(RouteRequest(profile, request), **changes)  # type: ignore[arg-type]


async def _profile(world: World, name: str, *bindings: tuple[UUID, str], **rules: object) -> None:
    raw = [
        {"account_id": str(account), "model": model, "conditions": dict(rules)}
        for account, model in bindings
    ]
    await world.routing.put(ALICE, name, raw, None, world.clock.now())  # type: ignore[arg-type]


async def test_without_a_profile_every_enabled_model_is_a_binding(world: World) -> None:
    world.catalog[:] = [
        _entry(OPENAI, "sim-chat", enabled=False),
        _entry(DEEPSEEK, "sim-chat"),
    ]
    routed = await world.router.complete(ALICE, _route())
    assert (routed.account_id, routed.model) == (DEEPSEEK, "sim-chat")
    assert routed.response.content.startswith("simulated-")
    world.catalog.clear()
    with pytest.raises(NoRouteAvailable) as none:
        await world.router.complete(ALICE, _route())
    assert none.value.attempts == ()


async def test_context_budget_uses_the_native_executor_profile(world: World) -> None:
    chat = _entry(OPENAI, "sim-chat")
    quality = _entry(OPENAI, "sim-unavailable")
    world.catalog[:] = [
        replace(chat, info={**chat.info, "context_window": 8192}),
        replace(quality, info={**quality.info, "context_window": 64000}),
    ]
    await _profile(world, "chat", (OPENAI, "sim-chat"))
    await _profile(world, "quality", (OPENAI, "sim-unavailable"))
    assert await world.router.context_budget(ALICE, {}, tools=True) == ((8192,), 3.0)
    assert await world.router.context_budget(ALICE, {}, tools=True, profile="quality") == (
        (64000,),
        3.0,
    )


async def test_context_windows_follow_bindings_and_fence_undersized_routes(world: World) -> None:
    chat = _entry(OPENAI, "sim-chat")
    small = _entry(OPENAI, "sim-unavailable")
    world.catalog[:] = [
        replace(chat, info={**chat.info, "context_window": 128_000}),
        replace(small, info={**small.info, "context_window": 1024}),
    ]
    await _profile(world, "chat", (OPENAI, "sim-chat"))
    assert await world.router.context_budget(ALICE, {}, tools=True) == ((128_000,), 3.0)
    (current,) = await world.routing.profiles(ALICE)
    await world.routing.put(
        ALICE,
        "chat",
        [{"account_id": str(OPENAI), "model": name} for name in ("sim-unavailable", "sim-chat")],
        current.version,
        world.clock.now(),
    )
    routed = await world.router.complete(ALICE, _route(minimum_context_tokens=128_000))
    assert routed.model == "sim-chat"
    assert routed.attempts[0].outcome == "context_window"
    assert world.opened == [OPENAI]


async def test_compiled_prompt_usage_updates_the_next_weeks_context_budget(world: World) -> None:
    await _profile(world, "chat", (OPENAI, "sim-chat"))
    route = _route(minimum_context_tokens=4096)
    request = replace(route.request, messages=(ModelMessage("user", "A B C D E F G H"),))
    route = replace(route, request=request)
    for _ in range(12):
        call = await world.router.complete(ALICE, route)
    measured = len(request.messages[0].content.encode()) / call.response.input_tokens
    assert measured < 3
    assert await world.router.context_budget(ALICE, {}, tools=False) == ((16_384,), 3.0)
    world.clock.advance(timedelta(weeks=1))
    assert await world.router.context_budget(ALICE, {}, tools=False) == (
        (16_384,),
        max(1, measured),
    )
    assert await world.router.context_budget(TenantContext(UUID(int=3)), {}, tools=False) == (
        (16_384,),
        3.0,
    )
    world.clock.advance(timedelta(weeks=1))
    assert await world.router.context_budget(ALICE, {}, tools=False) == ((16_384,), 3.0)
    assert world.opened == [OPENAI] * 12


async def test_background_models_prefer_devices_and_fall_back_to_cpu(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device_id = UUID(int=2812)
    ready = True
    attempts: list[str] = []

    async def complete(request):
        attempts.append("device")
        if ready:
            return LocalCompletionResult(model="qwen3:4b", content="Device")
        raise ProviderUnavailable

    async def devices(ctx, run_id):
        assert ctx == ALICE
        return [LocalCandidate(device_id, "device-local", complete, model_id_feature("qwen3:4b"))]

    async def cpu(request):
        attempts.append("cpu")
        assert request.url.host == "127.0.0.1" and request.url.path == "/v1/chat/completions"
        return Response(
            200,
            json={
                "choices": [{"message": {"content": "CPU"}}],
                "usage": {"prompt_tokens": 4, "completion_tokens": 1},
            },
        )

    monkeypatch.setattr(
        world.router,
        "_local_completion",
        LocalCompletion(
            devices,
            cpu_url="http://127.0.0.1:8080",
            cpu_model="qwen3:1.7b",
            transport=MockTransport(cpu),
        ),
    )
    reply = await world.router.complete(ALICE, _route("summarize"))
    assert (reply.account_id, reply.response.content) == (device_id, "Device")
    assert attempts == ["device"]
    ready = False
    pieces = [piece async for piece in world.router.stream(ALICE, _route("distill"))]
    assert len(pieces) == 1 and pieces[0].routed is not None
    assert pieces[0].routed.account_id == LOCAL_CPU_ACCOUNT
    assert attempts == ["device", "device", "cpu"]
    window = (MONDAY_NOON, MONDAY_NOON + timedelta(hours=1))
    (total,) = await world.usage.totals(ALICE, None, *window, account_id=LOCAL_CPU_ACCOUNT)
    assert total.input_tokens == 4 and total.cost == {"usd": Decimal(0)}

    monkeypatch.setattr(
        world.router, "_local_completion", LocalCompletion(devices, cpu_url=None, cpu_model=None)
    )
    with pytest.raises(LocalBackgroundUnavailable):
        await world.router.complete(ALICE, _route("distill"))
    assert world.opened == []


@pytest.mark.parametrize("target", ({}, {"model": "qwen3:4b"}))
async def test_existing_limits_stop_local_inference_before_contacting_a_device(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    target: dict[str, str],
) -> None:
    model = "qwen3:4b"
    account = UUID(int=2812)

    async def complete(request):
        raise AssertionError("The device must not be contacted after the limit is reached")

    async def devices(ctx, run_id):
        return [LocalCandidate(account, "device-local", complete, model_id_feature(model))]

    monkeypatch.setattr(
        world.router, "_local_completion", LocalCompletion(devices, cpu_url=None, cpu_model=None)
    )
    now = world.clock.now()
    await world.usage.record(ALICE, UsageEntry(now, account, "instance", model, "ok"))
    await world.usage.create_limit(
        ALICE,
        LimitDraft(UUID(int=81), "One request", target, "day", Decimal(1), "requests", "pause"),
        now,
    )
    with pytest.raises(LimitReached):
        await world.router.complete(ALICE, _route("distill"))
    assert world.opened == []


async def test_switching_to_a_local_profile_cannot_open_a_hosted_account(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def devices(ctx, run_id):
        return []

    monkeypatch.setattr(
        world.router, "_local_completion", LocalCompletion(devices, cpu_url=None, cpu_model=None)
    )
    await _profile(world, "chat", (OPENAI, "sim-chat"))
    await _profile(world, "summarize", (DEEPSEEK, "sim-chat"))
    await world.usage.create_limit(
        ALICE,
        LimitDraft(
            UUID(int=82),
            "Switch after one call",
            {"account": str(OPENAI)},
            "day",
            Decimal(1),
            "requests",
            "switch",
            "summarize",
        ),
        world.clock.now(),
    )
    await world.router.complete(ALICE, _route())
    with pytest.raises(LocalBackgroundUnavailable):
        await world.router.complete(ALICE, _route())
    assert world.opened == [OPENAI]


def _no_devices(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    async def devices(ctx, run_id):
        return []

    monkeypatch.setattr(
        world.router, "_local_completion", LocalCompletion(devices, cpu_url=None, cpu_model=None)
    )


async def test_background_work_uses_the_model_its_owner_chose(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_devices(world, monkeypatch)
    # Nothing chosen: private text goes to no provider, however many are connected.
    with pytest.raises(LocalBackgroundUnavailable):
        await world.router.complete(ALICE, _route("summarize", background=True))
    assert world.opened == []
    assert await world.router.background_state(ALICE, "summarize") == BackgroundState("none", None)

    await _profile(world, "summarize", (OPENAI, "sim-unavailable"), (OPENAI, "sim-chat"))
    reply = await world.router.complete(ALICE, _route("summarize", background=True))
    assert (reply.account_id, reply.model, reply.trust) == (OPENAI, "sim-chat", "internal")
    assert [a.outcome for a in reply.attempts] == ["error", "ok"]
    window = (MONDAY_NOON - timedelta(hours=1), MONDAY_NOON + timedelta(hours=1))
    (total,) = await world.usage.totals(ALICE, None, *window, account_id=OPENAI)
    assert total.requests == 2 and total.cost["usd"] > 0
    assert await world.router.background_state(ALICE, "summarize") == BackgroundState(
        "chosen", None
    )
    # The choice for one kind of work says nothing about the other, nor about other people.
    with pytest.raises(LocalBackgroundUnavailable):
        await world.router.complete(ALICE, _route("distill", background=True))
    with pytest.raises(LocalBackgroundUnavailable):
        await world.router.complete(
            TenantContext(UUID(int=3)), _route("summarize", background=True)
        )


async def test_a_chosen_model_without_a_json_mode_still_does_the_work(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_devices(world, monkeypatch)
    world.catalog[:] = [_entry(OPENAI, "sim-chat", json=False)]
    seen: list[ModelRequest] = []

    async def answer(self: object, request: ModelRequest) -> ModelResponse:
        seen.append(request)
        return ModelResponse('Here it is:\n```json\n{"episodes": []}\n```', 3, 4)

    monkeypatch.setattr(OpenAICompatibleAdapter, "complete", answer)
    asked = replace(_route().request, response_format="json_object")
    route = _route("summarize", background=True, request=asked)
    await _profile(world, "summarize", (OPENAI, "sim-chat"))
    reply = await world.router.complete(ALICE, route)
    assert reply.response.content == '{"episodes": []}'
    assert seen[0].response_format == "text"
    # Nobody chose it for this kind of work, so automatic choice keeps to JSON models.
    with pytest.raises(NoRouteAvailable) as refused:
        await world.router.complete(ALICE, _route("classify", request=asked))
    assert [a.outcome for a in refused.value.attempts] == ["capability"]


async def test_automatic_choice_prefers_known_models_and_never_trains(world: World) -> None:
    world.catalog[:] = [
        _entry(DEEPSEEK, "sim-chat", discovered=True),
        _entry(DEEPSEEK, "a-stealth", training=True),
        _entry(OPENAI, "sim-unavailable"),
    ]
    reply = await world.router.complete(ALICE, _route())
    assert [(a.model, a.outcome) for a in reply.attempts] == [
        ("sim-unavailable", "error"),
        ("sim-chat", "ok"),
    ]
    world.catalog[:] = [_entry(OPENAI, "sim-chat", training=True)]
    with pytest.raises(NoRouteAvailable):
        await world.router.complete(ALICE, _route())
    await _profile(world, "chat", (OPENAI, "sim-chat"))
    assert (await world.router.complete(ALICE, _route())).model == "sim-chat"


async def test_background_work_waits_while_the_chosen_model_cannot_answer(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_devices(world, monkeypatch)
    await _profile(world, "summarize", (OPENAI, "sim-unavailable"))
    route = _route("summarize", background=True)
    with pytest.raises(LocalBackgroundUnavailable):
        await world.router.complete(ALICE, route)
    assert await world.router.background_state(ALICE, "summarize") == BackgroundState(
        "chosen", "error"
    )
    world.catalog[:] = [
        _entry(OPENAI, "sim-unavailable", enabled=False),
        _entry(OPENAI, "sim-chat"),
    ]
    with pytest.raises(LocalBackgroundUnavailable):
        await world.router.complete(ALICE, route)
    assert world.opened == [OPENAI]
    assert await world.router.background_state(ALICE, "summarize") == BackgroundState(
        "none", "unavailable"
    )


@pytest.mark.parametrize("action", ("pause", "switch"))
async def test_a_spending_limit_makes_chosen_background_work_wait(
    world: World, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    _no_devices(world, monkeypatch)
    await _profile(world, "summarize", (OPENAI, "sim-chat"))
    await world.usage.create_limit(
        ALICE,
        LimitDraft(
            UUID(int=83),
            "One a day",
            {"account": str(OPENAI)},
            "day",
            Decimal(1),
            "requests",
            action,
            "chat" if action == "switch" else None,
        ),
        world.clock.now(),
    )
    route = _route("summarize", background=True)
    await world.router.complete(ALICE, route)
    with pytest.raises(LocalBackgroundUnavailable):
        await world.router.complete(ALICE, route)
    assert world.opened == [OPENAI]
    assert await world.router.background_state(ALICE, "summarize") == BackgroundState(
        "chosen", "limit"
    )


async def test_an_answer_cut_short_is_a_bounded_failure_not_a_wait(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_devices(world, monkeypatch)
    await _profile(world, "summarize", (OPENAI, "sim-chat"))
    asked: list[int | None] = []

    class Cut:
        last_limits = RateLimits()

        async def complete(self, request: ModelRequest) -> ModelResponse:
            asked.append(request.max_output_tokens)
            return ModelResponse("Half a", 5, 5, model="sim-chat", finish_reason="length")

    @asynccontextmanager
    async def cut(ctx: TenantContext, account: UUID) -> AsyncIterator[Cut]:
        yield Cut()

    monkeypatch.setattr(world.router, "_open", cut)
    with pytest.raises(ProviderRequestError):
        await world.router.complete(ALICE, _route("summarize", background=True))
    # Room for models that reason before they write, and once more when that was not enough.
    assert asked == [8192, 32_768]
    assert (await world.router.background_state(ALICE, "summarize")).problem == "incomplete"


async def test_a_model_that_only_reasoned_is_asked_again_with_more_room(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_devices(world, monkeypatch)
    await _profile(world, "summarize", (OPENAI, "sim-chat"))
    asked: list[int | None] = []

    class Thinker:
        last_limits = RateLimits()

        async def complete(self, request: ModelRequest) -> ModelResponse:
            asked.append(request.max_output_tokens)
            if request.max_output_tokens == 8192:
                return ModelResponse("", 5, 8192, model="sim-chat", finish_reason="length")
            return ModelResponse("Done", 5, 15_612, model="sim-chat")

    @asynccontextmanager
    async def thinker(ctx: TenantContext, account: UUID) -> AsyncIterator[Thinker]:
        yield Thinker()

    monkeypatch.setattr(world.router, "_open", thinker)
    for _ in range(2):
        routed = await world.router.complete(ALICE, _route("summarize", background=True))
        assert routed.response.content == "Done"
    # Known by now: the second time starts with the room it needs.
    assert asked == [8192, 32_768, 32_768]
    assert (await world.router.background_state(ALICE, "summarize")).problem is None


async def test_failover_follows_the_profile_and_records_every_attempt(world: World) -> None:
    await _profile(
        world,
        "chat",
        (OPENAI, "sim-rate-limited"),
        (OPENAI, "sim-unavailable"),
        (OPENAI, "sim-chat"),
    )
    scope = f"user:{ALICE.user_id}/notes"
    routed = await world.router.complete(ALICE, _route(attribution=Attribution(scope_id=scope)))
    assert routed.model == "sim-chat"
    assert [a.outcome for a in routed.attempts] == ["rate_limited", "error", "ok"]
    window = (MONDAY_NOON - timedelta(hours=1), MONDAY_NOON + timedelta(hours=1))
    (total,) = await world.usage.totals(ALICE, "project", *window)
    assert (total.key, total.requests, total.errors) == (scope, 3, 2)
    assert total.cost["usd"] > 0


async def test_explicit_profile_skips_a_model_disabled_after_save(world: World) -> None:
    await _profile(world, "chat", (OPENAI, "sim-chat"), (DEEPSEEK, "sim-chat"))
    world.catalog[0] = _entry(OPENAI, "sim-chat", enabled=False)
    routed = await world.router.complete(ALICE, _route())
    assert world.opened == [DEEPSEEK]
    assert [attempt.outcome for attempt in routed.attempts] == ["disabled", "ok"]


async def test_conditions_skip_bindings_with_a_reason(world: World) -> None:
    await _profile(world, "tools", (DEEPSEEK, "sim-chat"), (OPENAI, "sim-chat"))
    search = ToolSpec("search", "Search", {"type": "object"})
    tooled = replace(_route("tools").request, tools=(search,))
    routed = await world.router.complete(ALICE, _route("tools", request=tooled))
    assert [(a.account_id, a.outcome) for a in routed.attempts] == [
        (DEEPSEEK, "capability"),
        (OPENAI, "ok"),
    ]
    assert routed.response.tool_calls[0].name == "search"

    await _profile(world, "cheap", (DEEPSEEK, "sim-chat"), avoid_peak=True)
    world.clock.advance(timedelta(hours=-10))  # Monday 02:00 UTC is DeepSeek peak time.
    with pytest.raises(NoRouteAvailable) as peak:
        await world.router.complete(ALICE, _route("cheap"))
    assert [a.outcome for a in peak.value.attempts] == ["peak"]

    await _profile(world, "scoped", (OPENAI, "sim-chat"), projects=["user:x/work"])
    with pytest.raises(NoRouteAvailable) as scoped:
        await world.router.complete(ALICE, _route("scoped"))
    assert [a.outcome for a in scoped.value.attempts] == ["project"]

    await world.usage.observe(
        ALICE,
        [
            QuotaWindow(
                OPENAI, "weekly", "provider", Decimal(100), Decimal(95), "percent", "near",
                None, world.clock.now(),
            )
        ],
    )  # fmt: skip
    await _profile(world, "headroom", (OPENAI, "sim-chat"), min_quota_headroom="10")
    with pytest.raises(NoRouteAvailable) as quota:
        await world.router.complete(ALICE, _route("headroom"))
    assert [a.outcome for a in quota.value.attempts] == ["quota"]


async def test_repeated_failures_open_the_circuit(world: World) -> None:
    await _profile(world, "chat", (OPENAI, "sim-unavailable"))
    for _ in range(5):
        with pytest.raises(NoRouteAvailable):
            await world.router.complete(ALICE, _route())
    world.opened.clear()
    with pytest.raises(NoRouteAvailable) as blocked:
        await world.router.complete(ALICE, _route())
    assert [a.outcome for a in blocked.value.attempts] == ["circuit_open"]
    assert world.opened == []  # No credential was decrypted for an open circuit.


async def test_limits_pause_switch_or_warn(world: World) -> None:
    now = world.clock.now()
    await _profile(world, "chat", (OPENAI, "sim-chat"))
    await _profile(world, "fallback", (DEEPSEEK, "sim-chat"))
    pause = LimitDraft(UUID(int=1), "One a day", {}, "day", Decimal(1), "requests", "pause")
    await world.usage.create_limit(ALICE, pause, now)
    await world.router.complete(ALICE, _route())
    with pytest.raises(LimitReached) as reached:
        await world.router.complete(ALICE, _route())
    assert (reached.value.limit_id, reached.value.action) == (pause.id, "pause")

    await world.usage.delete_limit(ALICE, pause.id)
    switch = replace(
        pause,
        id=UUID(int=2),
        target={"account": str(OPENAI)},
        action="switch",
        switch_profile="fallback",
    )
    await world.usage.create_limit(ALICE, switch, now)
    routed = await world.router.complete(ALICE, _route())
    assert routed.account_id == DEEPSEEK

    await world.usage.delete_limit(ALICE, switch.id)
    warn = replace(pause, id=UUID(int=3), action="warn")
    await world.usage.create_limit(ALICE, warn, now)
    assert (await world.router.complete(ALICE, _route())).warnings == (warn.id,)


async def test_quota_holds_until_completed_call_usage_is_committed(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _profile(world, "chat", (OPENAI, "sim-chat"))
    pause = LimitDraft(UUID(int=4), "One request", {}, "day", Decimal(1), "requests", "pause")
    await world.usage.create_limit(ALICE, pause, world.clock.now())
    original = world.usage.record
    writing = asyncio.Event()
    commit = asyncio.Event()

    async def wait_to_record(ctx, entry):
        writing.set()
        await commit.wait()
        await original(ctx, entry)

    monkeypatch.setattr(world.usage, "record", wait_to_record)
    first = asyncio.create_task(world.router.complete(ALICE, _route()))
    second = None
    try:
        await asyncio.wait_for(writing.wait(), 2)
        second = asyncio.create_task(world.router.complete(ALICE, _route()))
        await asyncio.wait({second}, timeout=0.05)
        assert world.opened == [OPENAI]
    finally:
        commit.set()
        if second is None:
            first.cancel()
        await asyncio.gather(first, *([] if second is None else [second]), return_exceptions=True)
    await first
    assert second is not None
    with pytest.raises(LimitReached):
        await second


async def test_workflow_reserves_across_sibling_tasks_before_opening_provider(
    world: World, monkeypatch
) -> None:
    await _profile(world, "chat", (OPENAI, "sim-chat"))
    run = UUID(int=400)
    a, b = UUID(int=401), UUID(int=402)
    for task in (a, b):
        world.usage.workflows[ALICE.user_id, task] = WorkflowBudget(run, 1500)
    original = world.router._open
    entered, resume = asyncio.Event(), asyncio.Event()

    @asynccontextmanager
    async def slow(ctx, account):
        async with original(ctx, account) as adapter:
            entered.set()
            await resume.wait()
            yield adapter

    monkeypatch.setattr(world.router, "_open", slow)
    first = asyncio.create_task(
        world.router.complete(ALICE, _route(attribution=Attribution(task_id=a)))
    )
    try:
        await asyncio.wait_for(entered.wait(), 2)
        with pytest.raises(LimitReached) as rejected:
            await world.router.complete(ALICE, _route(attribution=Attribution(task_id=b)))
        assert rejected.value.limit_id == run
        assert (await world.usage.workflow_budget(ALICE, a)).remaining == 0
    finally:
        resume.set()
        await first
    assert world.opened == [OPENAI]
    assert not world.router._reserved


async def test_workflow_rejects_first_call_when_remaining_tokens_are_insufficient(
    world: World,
) -> None:
    await _profile(world, "chat", (OPENAI, "sim-chat"))
    task = UUID(int=405)
    world.usage.workflows[ALICE.user_id, task] = WorkflowBudget(UUID(int=404), 10)
    with pytest.raises(LimitReached):
        await world.router.complete(ALICE, _route(attribution=Attribution(task_id=task)))
    assert not world.opened
    assert not world.router._reserved


async def test_sticky_keys_reuse_the_binding_that_worked(world: World) -> None:
    await _profile(world, "chat", (OPENAI, "sim-unavailable"), (OPENAI, "sim-chat"))
    first = await world.router.complete(ALICE, _route(sticky_key="thread-1"))
    assert [a.outcome for a in first.attempts] == ["error", "ok"]
    again = await world.router.complete(ALICE, _route(sticky_key="thread-1"))
    assert [(a.model, a.outcome) for a in again.attempts] == [("sim-chat", "ok")]
    other = await world.router.complete(ALICE, _route(sticky_key="thread-2"))
    assert [a.outcome for a in other.attempts] == ["error", "ok"]


async def test_streaming_yields_text_then_the_routed_response(world: World) -> None:
    await _profile(world, "chat", (OPENAI, "sim-rate-limited"), (OPENAI, "sim-chat"))
    pieces = [delta async for delta in world.router.stream(ALICE, _route())]
    assert [p.kind for p in pieces][-1] == "done"
    text = "".join(p.text for p in pieces if p.kind == "token")
    routed = pieces[-1].routed
    assert routed is not None and text.strip() == routed.response.content.strip()
    assert [a.outcome for a in routed.attempts] == ["rate_limited", "ok"]


async def test_layers_override_the_users_profile(world: World) -> None:
    await _profile(world, "chat", (OPENAI, "sim-chat"))
    from mantle.models.routing import Binding

    bot_layer = {"chat": [Binding(DEEPSEEK, "sim-chat")]}
    routed = await world.router.complete(ALICE, _route(layers=(bot_layer,)))
    assert routed.account_id == DEEPSEEK


@pytest.mark.parametrize(
    ("finish", "cut"), [("stop", False), ("length", True), ("max_tokens", True)]
)
async def test_the_runtime_learns_that_an_answer_was_cut_short(finish: str, cut: bool) -> None:
    class Router:
        async def stream(
            self, ctx: TenantContext, route: RouteRequest
        ) -> AsyncIterator[RouteDelta]:
            answer = ModelResponse("Half", 1, 1, finish_reason=finish)
            yield RouteDelta("done", routed=RoutedResponse(answer, UUID(int=1), "sim", ()))

    caller = RouterCaller(cast(ModelRouter, Router()))
    call = ModelCall("chat", (Message("user", "Hi"),))
    (piece,) = [p async for p in caller.stream(TenantContext(UUID(int=9)), call)]
    assert piece.reply is not None and piece.reply.cut_short is cut


@pytest.mark.parametrize(
    ("error", "transient"),
    [
        (NoRouteAvailable([Attempt(OPENAI, "sim", "error")]), True),
        (NoRouteAvailable([Attempt(OPENAI, "sim", "circuit_open")]), True),
        (NoRouteAvailable([Attempt(OPENAI, "sim", "credential")]), False),
        (NoRouteAvailable([Attempt(OPENAI, "sim", "disabled")]), False),
        (NoRouteAvailable(()), False),
        (ProviderUnavailable("interrupted"), True),
        (ProviderAuthError("refused"), False),
        (ProviderRequestError("rejected"), False),
    ],
)
async def test_the_runtime_learns_whether_asking_again_may_help(
    error: Exception, transient: bool
) -> None:
    class Router:
        async def stream(
            self, ctx: TenantContext, route: RouteRequest
        ) -> AsyncIterator[RouteDelta]:
            raise error
            yield

    caller = RouterCaller(cast(ModelRouter, Router()))
    with pytest.raises(ModelUnavailable) as caught:
        _ = [p async for p in caller.stream(ALICE, ModelCall("chat", (Message("user", "Hi"),)))]
    assert caught.value.transient is transient
