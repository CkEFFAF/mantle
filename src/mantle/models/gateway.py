"""The model gateway: pick a binding, respect limits and health, call, record, fail over.

Every server-side model call goes through ``ModelRouter`` (m27). It depends only on
contracts: the routing and usage stores, a catalog source and an account opener that the
composition root builds from the provider store and the credential cipher.
"""

import asyncio
import math
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from typing import Literal, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from mantle_protocol.model_completion import model_id_feature
from pydantic import JsonValue

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.substrate.memory_protocol import Embedding
from mantle.substrate.routing_protocol import RoutingStore
from mantle.substrate.usage_protocol import UsageEntry, UsageLimit, UsageStore

from .embedding import EmbeddingGateway, EmbeddingUnavailable, EmbedPurpose
from .health import HealthBoard, RateLimitWait
from .limits import blocks, period_bounds
from .local_completion import LOCAL_BACKGROUND_PROFILES, LocalCompletion
from .pricing import Price, cost, parse_prices, price_at, rate_period
from .protocol import (
    ModelRequest,
    ModelResponse,
    ProviderError,
    ProviderRateLimited,
    ProviderUnavailable,
    RateLimits,
    StreamDelta,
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


class NoRouteAvailable(RuntimeError):
    def __init__(self, attempts: Sequence[Attempt]) -> None:
        super().__init__("No model binding could serve the request")
        self.attempts = tuple(attempts)


class LocalBackgroundUnavailable(NoRouteAvailable):
    """The background profile is waiting for a configured local model."""


class LimitReached(RuntimeError):
    def __init__(self, limit: UsageLimit) -> None:
        super().__init__("A usage limit stops this call")
        self.limit_id = limit.id
        self.action = limit.action


@dataclass(frozen=True, slots=True)
class RouteDelta:
    """A streamed piece; ``done`` carries the routed response."""

    kind: Literal["token", "reasoning", "done"]
    text: str = ""
    routed: RoutedResponse | None = None


def _estimate_tokens(request: ModelRequest) -> tuple[int, int]:
    chars = sum(len(message.content) for message in request.messages)
    return math.ceil(chars / 4), request.max_output_tokens or _DEFAULT_OUTPUT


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
    ) -> None:
        self._clock = clock
        self._routing = routing
        self._usage = usage
        self._catalog = catalog
        self._open = open_account
        self._health = health or HealthBoard(clock)
        self._embedding = embedding
        self._local_completion = local_completion
        self._sticky: dict[tuple[UUID, str], tuple[UUID, str]] = {}
        self._reserved: dict[UUID, Decimal] = {}
        self._locks: dict[UUID, asyncio.Lock] = {}

    # Selection -----------------------------------------------------------------------

    async def _candidates(
        self, ctx: TenantContext, route: RouteRequest, profile: str
    ) -> tuple[list[Binding], dict[tuple[UUID, str], CatalogEntry], Situation]:
        entries = {(e.account_id, e.model): e for e in await self._catalog(ctx)}
        user_layer = {
            p.profile: [_binding(raw) for raw in p.bindings]
            for p in await self._routing.profiles(ctx)
        }
        bindings = resolve(profile, [user_layer, *route.layers])
        if not bindings:
            bindings = [
                Binding(e.account_id, e.model)
                for e in sorted(entries.values(), key=lambda e: (e.adapter, e.model))
                if e.enabled
            ]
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
        if request.response_format == "json_object":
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
    ) -> tuple[list[tuple[UUID, Decimal]], list[UUID]]:
        """Check every matching limit and hold the estimate against each until the call ends."""
        now = self._clock.now()
        zone = ZoneInfo(route.time_zone)
        tokens_in, tokens_out = _estimate_tokens(route.request)
        held: list[tuple[UUID, Decimal]] = []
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
            for limit_id, amount in held:
                self._reserved[limit_id] = self._reserved.get(limit_id, Decimal(0)) + amount
        return held, warnings

    def _release(self, held: Sequence[tuple[UUID, Decimal]]) -> None:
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
        held: Sequence[tuple[UUID, Decimal]],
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
                if self._local_completion is not None and profile in LOCAL_BACKGROUND_PROFILES:
                    yield RouteDelta("done", routed=await self._complete_locally(ctx, route))
                    return
                async for delta in self._try_profile(ctx, route, profile, attempts, streaming):
                    yield delta
                return
            except _Switch as switch:
                if switched or switch.profile is None:
                    raise LimitReached(switch.limit) from None
                switched, profile = True, switch.profile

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
            request = replace(route.request, model=binding.model)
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
                attempts.append(Attempt(binding.account_id, binding.model, outcome))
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
