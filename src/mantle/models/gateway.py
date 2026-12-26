"""The model gateway: pick a binding, respect limits and health, call, record, fail over.

Every server-side model call goes through ``ModelRouter`` (m27). It depends only on
contracts: the routing and usage stores, a catalog source and an account opener that the
composition root builds from the provider store and the credential cipher.
"""

import asyncio
import json
import math
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from mantle_protocol.model_completion import model_id_feature
from pydantic import JsonValue

from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel
from mantle.substrate.memory_protocol import Embedding
from mantle.substrate.routing_protocol import RoutingStore
from mantle.substrate.usage_protocol import (
    HOSTED_DAILY_MICROUSD,
    HostedQuote,
    HostedTarget,
    Outcome,
    UsageEntry,
    UsageLimit,
    UsageStore,
    WorkflowBudget,
)

from .embedding import EmbeddingGateway, EmbeddingUnavailable, EmbedPurpose
from .health import HealthBoard, RateLimitWait
from .hosted_completion import HOSTED_TIMEOUT_S, HostedPricing, is_hosted_snapshot
from .limits import blocks, period_bounds
from .local_completion import LOCAL_BACKGROUND_PROFILES, LocalCompletion
from .pricing import Price, cost, parse_prices, price_at, rate_period
from .protocol import (
    CHAT_APIS,
    ChatApi,
    ModelRequest,
    ModelResponse,
    ProviderAuthError,
    ProviderError,
    ProviderRateLimited,
    ProviderRequestError,
    ProviderUnavailable,
    RateLimits,
    StreamDelta,
    returned_thinking,
)
from .routing import (
    Binding,
    Conditions,
    Situation,
    WindowView,
    capabilities_of,
    order,
    resolve,
    skip_reason,
)

_DEFAULT_OUTPUT = 1024
_ROOMS = (8192, 32_768)
CHOSEN_SECONDS = 330
"""Enough for one answer that was cut short and the longer one asked for after it."""
CUT_SHORT = frozenset({"length", "max_tokens"})
_DEFAULT_CONTEXT_WINDOW = (
    16_384  # What a model without a stated window is taken to hold; the tools alone need 3,000.
)
_DEFAULT_BYTES_PER_TOKEN = 3.0
_STICKY_LIMIT = 10_000
_LOCAL_PRICES: tuple[JsonValue, ...] = (
    {"from": "1970-01-01T00:00:00Z", "currency": "usd", "input": "0", "output": "0"},
)


class Adapter(Protocol):
    last_limits: RateLimits

    async def complete(self, request: ModelRequest) -> ModelResponse: ...

    def stream(self, request: ModelRequest) -> AsyncIterator[StreamDelta]: ...


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    """A model the caller may use through one account."""

    account_id: UUID
    account_kind: Literal["user", "instance"]
    adapter: str
    model: str
    info: Mapping[str, JsonValue]
    prices: Sequence[JsonValue]
    enabled: bool
    hosted_account_version: int | None = None


type _HoldKey = UUID | tuple[Literal["workflow"], UUID]
type _Reservation = tuple[_HoldKey, Decimal]


type Catalog = Callable[[TenantContext], Awaitable[list[CatalogEntry]]]
type AccountOpener = Callable[[TenantContext, UUID], AbstractAsyncContextManager[Adapter]]


@dataclass(frozen=True, slots=True)
class Attribution:
    bot_id: UUID | None = None
    scope_id: str | None = None
    task_id: UUID | None = None
    run_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class RouteRequest:
    profile: str
    request: ModelRequest
    """``request.model`` is ignored; the binding decides the model."""
    attribution: Attribution = field(default_factory=Attribution)
    sticky_key: str | None = None
    layers: Sequence[Mapping[str, Sequence[Binding]]] = ()
    """Project, bot and task layers, least specific first, applied over the user's."""
    max_wait_s: float = 30.0
    time_zone: str = "UTC"
    background: bool = False
    minimum_context_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class Attempt:
    account_id: UUID
    model: str
    outcome: str


@dataclass(frozen=True, slots=True)
class RoutedResponse:
    response: ModelResponse
    account_id: UUID
    model: str
    attempts: tuple[Attempt, ...]
    warnings: tuple[UUID, ...] = ()
    """Limits with action ``warn`` that this call reached."""
    trust: TrustLevel = "internal"


_PASSING = frozenset({"error", "rate_limited", "circuit_open", "empty_stream"})
"""Attempts that failed for a reason that usually goes away without a change in Settings."""


class NoRouteAvailable(RuntimeError):
    def __init__(self, attempts: Sequence[Attempt]) -> None:
        super().__init__("No model binding could serve the request")
        self.attempts = tuple(attempts)

    @property
    def transient(self) -> bool:
        return any(attempt.outcome in _PASSING for attempt in self.attempts)


@dataclass(frozen=True, slots=True)
class BackgroundState:
    source: Literal["chosen", "device", "hosted", "none"]
    problem: str | None


class LocalBackgroundUnavailable(NoRouteAvailable):
    """Background work is waiting for a model that can do it."""


class LimitReached(RuntimeError):
    def __init__(self, limit: UsageLimit | WorkflowBudget) -> None:
        super().__init__("A usage limit stops this call")
        self.limit_id = limit.id
        self.action = "pause" if isinstance(limit, WorkflowBudget) else limit.action


@dataclass(frozen=True, slots=True)
class RouteDelta:
    """A streamed piece; ``done`` carries the routed response."""

    kind: Literal["token", "reasoning", "done"]
    text: str = ""
    routed: RoutedResponse | None = None


def _estimate_tokens(request: ModelRequest) -> tuple[int, int]:
    chars = sum(len(message.content) for message in request.messages)
    return math.ceil(chars / 4), request.max_output_tokens or _DEFAULT_OUTPUT


def _prompt_bytes(request: ModelRequest, adapter: str = "", model: str = "") -> int:
    text = sum(
        len(message.content.encode())
        + len(returned_thinking(adapter, model, request, message).encode())
        for message in request.messages
    )
    tools = [asdict(tool) for tool in request.tools]
    calls = [asdict(call) for message in request.messages for call in message.tool_calls]
    return text + sum(
        len(json.dumps(items, ensure_ascii=False, separators=(",", ":")).encode())
        for items in (tools, calls)
        if items
    )


def _bare_json(text: str) -> str:
    """The object inside an answer from a model that wraps it in a code fence or a remark."""
    start, end = text.find("{"), text.rfind("}")
    if text.lstrip().startswith("{") or not 0 <= start < end:
        return text
    inner = text[start : end + 1]
    try:
        json.loads(inner)
    except ValueError:
        return text
    return inner


def _api(entry: CatalogEntry) -> ChatApi | None:
    return next((api for api in CHAT_APIS if api == entry.info.get("api")), None)


def _context_window(entry: CatalogEntry) -> int:
    size = entry.info.get("context_window")
    return size if type(size) is int and 1024 <= size <= 2_000_000 else _DEFAULT_CONTEXT_WINDOW


def _targets(
    limit: UsageLimit, binding: Binding, attribution: Attribution, *, model_id: str | None = None
) -> bool:
    values = {
        "bot": None if attribution.bot_id is None else str(attribution.bot_id),
        "project": attribution.scope_id,
        "account": str(binding.account_id),
        "model": binding.model,
    }
    for key, wanted in limit.target.items():
        found = values.get(key)
        if key == "project":
            if found is None or not (found == wanted or found.startswith(wanted + "/")):
                return False
        elif key == "model" and model_id is not None:
            if model_id_feature(wanted) != model_id:
                return False
        elif found != wanted:
            return False
    return True


def _hosted_pricing(entry: CatalogEntry) -> HostedPricing | None:
    if not (
        entry.enabled
        and entry.hosted_account_version is not None
        and entry.adapter == "openai"
        and entry.account_kind == "user"
        and entry.info.get("json") is True
        and is_hosted_snapshot(entry.model)
    ):
        return None
    pricing = HostedPricing.in_catalog(entry.info)
    if pricing is None or pricing.reserve_micros(1) > HOSTED_DAILY_MICROUSD:
        return None
    return pricing


class ModelRouter:
    def __init__(
        self,
        *,
        clock: Clock,
        routing: RoutingStore,
        usage: UsageStore,
        catalog: Catalog,
        open_account: AccountOpener,
        health: HealthBoard | None = None,
        embedding: EmbeddingGateway | None = None,
        local_completion: LocalCompletion | None = None,
        open_hosted: AccountOpener | None = None,
        hosted_ids: IdSource | None = None,
    ) -> None:
        self._clock = clock
        self._routing = routing
        self._usage = usage
        self._catalog = catalog
        self._open = open_account
        self._health = health or HealthBoard(clock)
        self._embedding = embedding
        self._local_completion = local_completion
        self._open_hosted = open_hosted
        self._hosted_ids = hosted_ids
        if (open_hosted is None) != (hosted_ids is None):
            raise ValueError("Hosted completions require an account opener and reservation IDs")
        self._sticky: dict[tuple[UUID, str], tuple[UUID, str]] = {}
        self._stalled: dict[tuple[UUID, str], str] = {}
        self._roomy: set[tuple[UUID, str]] = set()  # Chosen models known to need more.
        self._calibration: dict[UUID, tuple[datetime, dict[str, float]]] = {}
        self._reserved: dict[_HoldKey, Decimal] = {}
        self._locks: dict[UUID, asyncio.Lock] = {}

    async def context_budget(
        self,
        ctx: TenantContext,
        bot_profiles: Mapping[str, JsonValue],
        *,
        tools: bool,
        profile: str = "chat",
    ) -> tuple[tuple[int, ...], float]:
        """Return eligible profile windows and a conservative estimate across fallback providers."""
        bindings, entries, _ = await self._resolved_catalog(
            ctx, profile, (profile_layer(bot_profiles),)
        )
        eligible = [
            entry
            for binding in bindings
            if (entry := entries.get((binding.account_id, binding.model))) is not None
            and entry.enabled
            and (not tools or "tools" in capabilities_of(entry.info))
        ]
        if not eligible:
            return (_DEFAULT_CONTEXT_WINDOW,), _DEFAULT_BYTES_PER_TOKEN
        ratios = await self._prompt_calibration(ctx)
        bytes_per_token = min(
            _DEFAULT_BYTES_PER_TOKEN,
            min(ratios.get(entry.adapter, _DEFAULT_BYTES_PER_TOKEN) for entry in eligible),
        )
        return tuple(sorted({_context_window(entry) for entry in eligible})), max(
            1.0, bytes_per_token
        )

    async def _prompt_calibration(self, ctx: TenantContext) -> dict[str, float]:
        now = self._clock.now().astimezone(UTC)
        week = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(
            days=now.weekday()
        )
        cached = self._calibration.get(ctx.user_id)
        if cached is not None and cached[0] == week:
            return cached[1]
        ratios = await self._usage.prompt_calibration(ctx, week - timedelta(weeks=1), week)
        if len(self._calibration) >= _STICKY_LIMIT and ctx.user_id not in self._calibration:
            self._calibration.pop(next(iter(self._calibration)))
        self._calibration[ctx.user_id] = week, ratios
        return ratios

    # Selection -----------------------------------------------------------------------

    async def hosted_targets(self, ctx: TenantContext) -> list[HostedTarget]:
        if self._open_hosted is None:
            return []
        return [
            HostedTarget(entry.account_id, entry.model)
            for entry in await self._catalog(ctx)
            if _hosted_pricing(entry) is not None
        ]

    async def _resolved_catalog(
        self, ctx: TenantContext, profile: str, layers: Sequence[Mapping[str, Sequence[Binding]]]
    ) -> tuple[list[Binding], dict[tuple[UUID, str], CatalogEntry], bool]:
        """The models to try, everything on offer, and whether somebody chose the former."""
        entries = {(e.account_id, e.model): e for e in await self._catalog(ctx)}
        user_layer = {
            p.profile: [_binding(raw) for raw in p.bindings]
            for p in await self._routing.profiles(ctx)
        }
        bindings = resolve(profile, [user_layer, *layers])
        chosen = bool(bindings)
        # Background work reads private conversations: it never picks a provider by itself.
        if not bindings and not self._on_device(profile):
            bindings = [
                Binding(e.account_id, e.model)
                for e in sorted(
                    entries.values(),
                    key=lambda e: (e.info.get("discovered") is True, e.adapter, e.model),
                )
                # A provider that trains on what it is sent has to be chosen by the owner.
                if e.enabled and e.info.get("training") is not True
            ]
        return bindings, entries, chosen

    async def _candidates(
        self, ctx: TenantContext, route: RouteRequest, profile: str
    ) -> tuple[list[Binding], dict[tuple[UUID, str], CatalogEntry], Situation]:
        bindings, entries, chosen = await self._resolved_catalog(ctx, profile, route.layers)
        now = self._clock.now()
        request = route.request
        tokens_in, tokens_out = _estimate_tokens(request)
        windows: dict[UUID, list[WindowView]] = {}
        for window in await self._usage.windows(ctx):
            if window.source == "provider":
                windows.setdefault(window.account_id, []).append(
                    WindowView(
                        window.kind,
                        window.used_value,
                        window.limit_value,
                        window.unit,
                        window.status,
                    )
                )
        estimates: dict[tuple[UUID, str], Decimal | None] = {}
        for key, entry in entries.items():
            price = price_at(parse_prices(entry.prices), now)
            period = rate_period(entry.adapter, now)
            estimates[key] = (
                None if price is None else cost(price, period, tokens_in, 0, tokens_out)
            )
        needs = set()
        if request.tools:
            needs.add("tools")
        # Work the owner gave to a model runs there even without a JSON mode: the prompt asks
        # for JSON and the reader checks it. Automatic choice keeps to models that have one.
        if request.response_format == "json_object" and not chosen:
            needs.add("json")
        situation = Situation(
            needs=frozenset(needs),
            scope_id=route.attribution.scope_id,
            peak={e.account_id: rate_period(e.adapter, now) == "peak" for e in entries.values()},
            windows=windows,
            capabilities={key: capabilities_of(e.info) for key, e in entries.items()},
            estimates=estimates,
        )
        return bindings, entries, situation

    # Limits ----------------------------------------------------------------------------

    async def _reserve(
        self,
        ctx: TenantContext,
        route: RouteRequest,
        binding: Binding,
        entry: CatalogEntry,
        estimate: Decimal | None,
        *,
        model_id: str | None = None,
    ) -> tuple[list[_Reservation], list[UUID]]:
        """Check every matching limit and hold the estimate against each until the call ends."""
        now = self._clock.now()
        zone = ZoneInfo(route.time_zone)
        tokens_in, tokens_out = _estimate_tokens(route.request)
        held: list[_Reservation] = []
        warnings: list[UUID] = []
        lock = self._locks.setdefault(ctx.user_id, asyncio.Lock())
        async with lock:
            for limit in await self._usage.limits(ctx):
                bounds = period_bounds(limit.period, now, zone)
                if bounds is None or not _targets(
                    limit, binding, route.attribution, model_id=model_id
                ):
                    continue
                if limit.unit == "tokens":
                    amount = Decimal(tokens_in + tokens_out)
                elif limit.unit == "requests":
                    amount = Decimal(1)
                elif limit.unit == _currency(entry, now) and estimate is not None:
                    amount = estimate
                else:
                    continue
                spent = await self._usage.spent(ctx, limit.target, limit.unit, *bounds)
                pending = self._reserved.get(limit.id, Decimal(0))
                if spent + pending + amount <= limit.amount:
                    held.append((limit.id, amount))
                    continue
                if blocks(limit.action):
                    raise LimitReached(limit)
                if limit.action == "switch":
                    raise _Switch(limit)
                warnings.append(limit.id)
                held.append((limit.id, amount))
            if route.attribution.task_id:
                budget = await self._usage.workflow_budget(ctx, route.attribution.task_id)
                if budget is not None:
                    # Share the hold across sibling tasks. Include tool definitions,
                    # tool calls and multibyte prompts in the preflight estimate.
                    workflow_key: _HoldKey = ("workflow", budget.id)
                    estimate_tokens = Decimal(
                        _prompt_bytes(route.request, entry.adapter, entry.model) + tokens_out
                    )
                    if (
                        self._reserved.get(workflow_key, Decimal(0)) + estimate_tokens
                        > budget.remaining
                    ):
                        await self._usage.block_workflow_budget(ctx, budget.id)
                        raise LimitReached(budget)
                    held.append((workflow_key, estimate_tokens))
            for limit_id, amount in held:
                self._reserved[limit_id] = self._reserved.get(limit_id, Decimal(0)) + amount
        return held, warnings

    def _release(self, held: Sequence[_Reservation]) -> None:
        for limit_id, amount in held:
            left = self._reserved.get(limit_id, Decimal(0)) - amount
            if left > 0:
                self._reserved[limit_id] = left
            else:
                self._reserved.pop(limit_id, None)

    # Recording -------------------------------------------------------------------------

    async def _record(
        self,
        ctx: TenantContext,
        route: RouteRequest,
        entry: CatalogEntry,
        started: datetime,
        outcome: Literal["ok", "error", "rate_limited", "cancelled"],
        response: ModelResponse | None,
        first_token: datetime | None = None,
        *,
        held: Sequence[_Reservation],
    ) -> None:
        ended = self._clock.now()

        async def write() -> None:
            price: Price | None = price_at(parse_prices(entry.prices), started)
            period = rate_period(entry.adapter, started)
            amount = None
            if response is not None and price is not None:
                amount = cost(
                    price,
                    period,
                    response.input_tokens,
                    response.cached_tokens,
                    response.output_tokens,
                )
            prompt_bytes = (
                _prompt_bytes(route.request, entry.adapter, entry.model) or None
                if route.minimum_context_tokens is not None
                and outcome == "ok"
                and response is not None
                and response.input_tokens > 0
                else None
            )
            await self._usage.record(
                ctx,
                UsageEntry(
                    ts=started,
                    account_id=entry.account_id,
                    account_kind=entry.account_kind,
                    model=entry.model,
                    outcome=outcome,
                    input_tokens=0 if response is None else response.input_tokens,
                    cached_tokens=0 if response is None else response.cached_tokens,
                    output_tokens=0 if response is None else response.output_tokens,
                    reasoning_tokens=0 if response is None else response.reasoning_tokens,
                    cost=amount,
                    currency=None if amount is None or price is None else price.currency,
                    rate_period=period,
                    bot_id=route.attribution.bot_id,
                    scope_id=route.attribution.scope_id,
                    task_id=route.attribution.task_id,
                    run_id=route.attribution.run_id,
                    latency_ms=max(0, int((ended - started).total_seconds() * 1000)),
                    first_token_ms=None
                    if first_token is None
                    else max(0, int((first_token - started).total_seconds() * 1000)),
                    request_id=None if response is None else (response.request_id or None),
                    prompt_adapter=None if prompt_bytes is None else entry.adapter,
                    prompt_bytes=prompt_bytes,
                ),
            )

        async def commit() -> None:
            if not held:
                await write()
                return
            # A reserve must see either the pending amount or its committed usage.
            async with self._locks[ctx.user_id]:
                try:
                    await write()
                finally:
                    self._release(held)

        await asyncio.shield(commit())

    # Calls -----------------------------------------------------------------------------

    async def embed(
        self, ctx: TenantContext, texts: Sequence[str], *, purpose: EmbedPurpose = "document"
    ) -> list[Embedding]:
        if self._embedding is None:
            raise EmbeddingUnavailable("Local embeddings are not configured")
        return await self._embedding.embed(ctx, texts, purpose=purpose)

    async def complete(self, ctx: TenantContext, route: RouteRequest) -> RoutedResponse:
        final: RoutedResponse | None = None
        async for delta in self._run(ctx, route, streaming=False):
            final = delta.routed
        assert final is not None
        return final

    def stream(self, ctx: TenantContext, route: RouteRequest) -> AsyncIterator[RouteDelta]:
        """Stream text; failover happens only before the first piece reaches the caller."""
        return self._run(ctx, route, streaming=True)

    async def _run(
        self, ctx: TenantContext, route: RouteRequest, *, streaming: bool
    ) -> AsyncIterator[RouteDelta]:
        profile = route.profile
        attempts: list[Attempt] = []
        switched = False
        while True:
            try:
                if self._on_device(profile):
                    if profile == route.profile and await self._chosen(ctx, profile):
                        yield RouteDelta("done", routed=await self._complete_chosen(ctx, route))
                        return
                    try:
                        response = await self._complete_locally(ctx, route)
                    except LocalBackgroundUnavailable as local:
                        if (
                            not route.background
                            or profile != route.profile
                            or self._open_hosted is None
                        ):
                            raise
                        response = await self._complete_hosted(ctx, route, local.attempts)
                    yield RouteDelta("done", routed=response)
                    return
                async for delta in self._try_profile(ctx, route, profile, attempts, streaming):
                    yield delta
                return
            except _Switch as switch:
                if switched or switch.profile is None:
                    raise LimitReached(switch.limit) from None
                switched, profile = True, switch.profile

    def _on_device(self, profile: str) -> bool:
        return self._local_completion is not None and profile in LOCAL_BACKGROUND_PROFILES

    async def _chosen(self, ctx: TenantContext, profile: str) -> list[Binding]:
        """The models the owner picked for this background work; none means devices only."""
        return next(
            (
                [_binding(raw) for raw in row.bindings]
                for row in await self._routing.profiles(ctx)
                if row.profile == profile
            ),
            [],
        )

    async def background_state(self, ctx: TenantContext, profile: str) -> BackgroundState:
        """What would do this background work now, and why the last attempt had to wait."""
        problem = self._stalled.get((ctx.user_id, profile))
        chosen = await self._chosen(ctx, profile)
        if chosen:
            usable = {(e.account_id, e.model) for e in await self._catalog(ctx) if e.enabled}
            if not any((b.account_id, b.model) in usable for b in chosen):
                return BackgroundState("none", "unavailable")
            return BackgroundState("chosen", problem)
        if self._local_completion is not None and await self._local_completion.candidates(
            ctx, None
        ):
            return BackgroundState("device", None)
        target = (await self._usage.hosted_preference(ctx)).target
        if target is not None and target in await self.hosted_targets(ctx):
            return BackgroundState("hosted", None)
        return BackgroundState("none", None)

    async def _complete_chosen(self, ctx: TenantContext, route: RouteRequest) -> RoutedResponse:
        """Run background work on the owner's own choice; wait while that choice cannot answer.

        Its words count like the chat model's: trust still follows the messages it read.
        """
        key = ctx.user_id, route.profile
        request = route.request
        # Models that reason first spend the same allowance on it, some of them all of it.
        rooms = [max(request.max_output_tokens or 0, size) for size in _ROOMS]
        attempts: list[Attempt] = []
        final: RoutedResponse | None = None
        for room in dict.fromkeys(rooms[-1:] if key in self._roomy else rooms):
            route = replace(route, request=replace(request, max_output_tokens=room))
            try:
                async for delta in self._try_profile(
                    ctx, route, route.profile, attempts, streaming=False
                ):
                    final = delta.routed
            except (LimitReached, _Switch):
                self._stalled[key] = "limit"
                raise LocalBackgroundUnavailable(attempts) from None
            except NoRouteAvailable as error:
                self._stalled[key] = error.attempts[-1].outcome if error.attempts else "unavailable"
                raise LocalBackgroundUnavailable(error.attempts) from None
            assert final is not None
            answer = final.response
            if answer.content.strip() and answer.finish_reason not in CUT_SHORT:
                break
            self._roomy.add(key)
        else:
            # Paid for but unusable: an ordinary failure, so that retries stay bounded.
            self._stalled[key] = "incomplete"
            raise ProviderRequestError("The background model's answer is incomplete")
        assert final is not None
        self._stalled.pop(key, None)
        return final

    async def _complete_locally(self, ctx: TenantContext, route: RouteRequest) -> RoutedResponse:
        assert self._local_completion is not None
        attempts: list[Attempt] = []
        try:
            request = self._local_completion.prepare(route.request)
        except ProviderError:
            raise NoRouteAvailable(()) from None
        candidates = await self._local_completion.candidates(ctx, route.attribution.run_id)
        effective = replace(
            route, request=replace(route.request, max_output_tokens=request.max_output_tokens)
        )
        for candidate in candidates:
            binding = Binding(candidate.account_id, candidate.model)
            entry = CatalogEntry(
                candidate.account_id, "instance", "local", candidate.model, {}, _LOCAL_PRICES, True
            )
            try:
                held, warnings = await self._reserve(
                    ctx, effective, binding, entry, None, model_id=candidate.model_id
                )
            except _Switch as switch:
                raise LimitReached(switch.limit) from None
            started = self._clock.now()
            try:
                result = await candidate.invoke(request)
            except ProviderUnavailable:
                await self._record(ctx, effective, entry, started, "error", None, held=held)
                attempts.append(Attempt(candidate.account_id, candidate.model, "unavailable"))
                continue
            except asyncio.CancelledError:
                await self._record(ctx, effective, entry, started, "cancelled", None, held=held)
                raise
            except BaseException:
                self._release(held)
                raise
            response = ModelResponse(
                result.content, result.input_tokens, result.output_tokens, model=result.model
            )
            await self._record(
                ctx,
                effective,
                replace(entry, model=result.model),
                started,
                "ok",
                response,
                held=held,
            )
            attempts.append(Attempt(candidate.account_id, result.model, "ok"))
            return RoutedResponse(
                response, candidate.account_id, result.model, tuple(attempts), tuple(warnings)
            )
        raise LocalBackgroundUnavailable(attempts)

    async def _complete_hosted(
        self, ctx: TenantContext, route: RouteRequest, attempts: Sequence[Attempt]
    ) -> RoutedResponse:
        assert self._open_hosted is not None and self._hosted_ids is not None
        preference = await self._usage.hosted_preference(ctx)
        target = preference.target
        if target is None:
            raise LocalBackgroundUnavailable(attempts)
        match = next(
            (
                entry
                for entry in await self._catalog(ctx)
                if (entry.account_id, entry.model) == (target.account_id, target.model)
            ),
            None,
        )
        pricing = None if match is None else _hosted_pricing(match)
        if match is None or pricing is None:
            raise LocalBackgroundUnavailable(attempts)
        assert match.hosted_account_version is not None
        output_tokens = route.request.max_output_tokens or _DEFAULT_OUTPUT
        maximum = pricing.reserve_micros(output_tokens)
        if maximum > HOSTED_DAILY_MICROUSD:
            raise LocalBackgroundUnavailable(attempts)
        quote = HostedQuote(maximum, match.hosted_account_version, match.info["hosted_fallback"])

        request = replace(
            route.request, model=target.model, max_output_tokens=output_tokens, hosted_fallback=True
        )
        effective = replace(route, request=request)
        entry = replace(match, prices=pricing.usage_prices())
        binding = Binding(target.account_id, target.model)
        try:
            held, warnings = await self._reserve(
                ctx, effective, binding, entry, Decimal(maximum).scaleb(-6)
            )
        except (LimitReached, _Switch):
            raise LocalBackgroundUnavailable(attempts) from None

        call_id = self._hosted_ids()
        started: datetime | None = None
        outcome: Outcome = "error"
        response: ModelResponse | None = None
        try:
            async with self._open_hosted(ctx, target.account_id) as adapter:
                started = await self._usage.reserve_hosted(
                    ctx, preference, call_id, quote, self._clock
                )
                if started is None:
                    raise LocalBackgroundUnavailable(attempts)
                async with asyncio.timeout(HOSTED_TIMEOUT_S):
                    result = await adapter.complete(request)
            charge = pricing.measured_micros(result, output_tokens)
            if charge is None or result.model != target.model:
                raise ProviderUnavailable("Hosted fallback metering is unavailable")
            if not await self._usage.settle_hosted(ctx, call_id, charge):
                raise ProviderUnavailable("Hosted fallback metering could not be settled")
            response = result
            if (
                not isinstance(result.content, str)
                or not result.content.strip()
                or result.tool_calls
                or result.finish_reason != "stop"
            ):
                raise ProviderUnavailable("Hosted fallback response is incomplete")
            outcome = "ok"
        except (ProviderError, TimeoutError):
            raise LocalBackgroundUnavailable(
                [*attempts, Attempt(target.account_id, target.model, "unavailable")]
            ) from None
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            if started is not None:
                await self._record(ctx, effective, entry, started, outcome, response, held=held)
            else:
                self._release(held)
        assert response is not None
        return RoutedResponse(
            response,
            target.account_id,
            target.model,
            (*attempts, Attempt(target.account_id, target.model, "ok")),
            tuple(warnings),
            trust="untrusted",
        )

    async def _try_profile(
        self,
        ctx: TenantContext,
        route: RouteRequest,
        profile: str,
        attempts: list[Attempt],
        streaming: bool,
    ) -> AsyncIterator[RouteDelta]:
        bindings, entries, situation = await self._candidates(ctx, route, profile)
        sticky_key = None if route.sticky_key is None else (ctx.user_id, route.sticky_key)
        for binding in order(bindings, self._sticky.get(sticky_key) if sticky_key else None):
            key = (binding.account_id, binding.model)
            entry = entries.get(key)
            if entry is None:
                attempts.append(Attempt(binding.account_id, binding.model, "unavailable"))
                continue
            if not entry.enabled:
                attempts.append(Attempt(binding.account_id, binding.model, "disabled"))
                continue
            if (
                route.minimum_context_tokens is not None
                and _context_window(entry) < route.minimum_context_tokens
            ):
                attempts.append(Attempt(binding.account_id, binding.model, "context_window"))
                continue
            reason = skip_reason(binding, situation)
            if reason is not None:
                attempts.append(Attempt(binding.account_id, binding.model, reason))
                continue
            breaker = self._health.breaker(str(binding.account_id), binding.model)
            if not breaker.allow():
                attempts.append(Attempt(binding.account_id, binding.model, "circuit_open"))
                continue
            bucket = self._health.bucket(str(binding.account_id), binding.model)
            try:
                await bucket.take(route.max_wait_s)
            except RateLimitWait:
                attempts.append(Attempt(binding.account_id, binding.model, "rate_limited"))
                continue
            held, warnings = await self._reserve(
                ctx, route, binding, entry, situation.estimates.get(key)
            )
            request = replace(route.request, model=binding.model, api=_api(entry))
            wants_json = request.response_format == "json_object"
            if wants_json and entry.info.get("json") is not True:
                request = replace(request, response_format="text")
            if request.max_output_tokens is None and any(isinstance(k, tuple) for k, _ in held):
                request = replace(request, max_output_tokens=_DEFAULT_OUTPUT)
            started = self._clock.now()
            emitted = False
            response: ModelResponse | None = None
            first: datetime | None = None
            try:
                async with self._open(ctx, binding.account_id) as adapter:
                    try:
                        if streaming:
                            async for piece in adapter.stream(request):
                                if piece.kind == "done":
                                    response = piece.response
                                else:
                                    first = first or self._clock.now()
                                    emitted = True
                                    yield RouteDelta(piece.kind, piece.text)
                        else:
                            response = await adapter.complete(request)
                    finally:
                        limits = adapter.last_limits
                        bucket.observe(limits.remaining_requests, limits.retry_after_s)
            except ProviderError as error:
                breaker.record(False)
                outcome: Literal["error", "rate_limited"] = (
                    "rate_limited" if isinstance(error, ProviderRateLimited) else "error"
                )
                if isinstance(error, ProviderRateLimited):
                    bucket.observe(0, error.retry_after_s)
                await self._record(ctx, route, entry, started, outcome, None, held=held)
                reason = "credential" if isinstance(error, ProviderAuthError) else outcome
                attempts.append(Attempt(binding.account_id, binding.model, reason))
                if emitted or not error.retryable:
                    raise
                continue
            except BaseException:
                await self._record(ctx, route, entry, started, "cancelled", None, held=held)
                raise
            if response is None:
                await self._record(ctx, route, entry, started, "error", None, held=held)
                raise NoRouteAvailable([*attempts, Attempt(*key, "empty_stream")])
            breaker.record(True)
            await self._record(ctx, route, entry, started, "ok", response, first, held=held)
            if wants_json:
                response = replace(response, content=_bare_json(response.content))
            attempts.append(Attempt(binding.account_id, binding.model, "ok"))
            if sticky_key is not None:
                if len(self._sticky) >= _STICKY_LIMIT:
                    self._sticky.pop(next(iter(self._sticky)))
                self._sticky[sticky_key] = key
            yield RouteDelta(
                "done",
                routed=RoutedResponse(
                    replace(response, model=response.model or binding.model),
                    binding.account_id,
                    binding.model,
                    tuple(attempts),
                    tuple(warnings),
                ),
            )
            return
        raise NoRouteAvailable(attempts)


class _Switch(Exception):
    def __init__(self, limit: UsageLimit) -> None:
        super().__init__("Switch profile")
        self.limit = limit
        self.profile = limit.switch_profile


def _currency(entry: CatalogEntry, at: datetime) -> str | None:
    price = price_at(parse_prices(entry.prices), at)
    return None if price is None else price.currency


def _binding(raw: Mapping[str, JsonValue]) -> Binding:
    """Read a stored binding; the route that stores them validates the shape."""
    rules = raw.get("conditions")
    conditions = rules if isinstance(rules, dict) else {}
    capabilities = conditions.get("capabilities")
    projects = conditions.get("projects")
    max_cost = conditions.get("max_cost_per_call")
    headroom = conditions.get("min_quota_headroom")
    return Binding(
        UUID(str(raw["account_id"])),
        str(raw["model"]),
        Conditions(
            capabilities=frozenset(str(c) for c in capabilities)
            if isinstance(capabilities, list)
            else frozenset(),
            max_cost_per_call=None if max_cost is None else Decimal(str(max_cost)),
            min_quota_headroom=None if headroom is None else Decimal(str(headroom)),
            avoid_peak=conditions.get("avoid_peak") is True,
            projects=tuple(str(p) for p in projects) if isinstance(projects, list) else (),
        ),
    )


def profile_layer(profiles: Mapping[str, JsonValue]) -> dict[str, list[Binding]]:
    """A routing layer from stored ``model_profiles`` (a bot's or a project's)."""
    return {
        name: [_binding(raw) for raw in bindings if isinstance(raw, dict)]
        for name, bindings in profiles.items()
        if isinstance(bindings, list)
    }
