"""Routing profiles: ordered model bindings, their conditions and the cascade (m27 §4.3)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal
from uuid import UUID

PROFILES = (
    "chat",
    "reasoning",
    "fast",
    "vision",
    "long-context",
    "summarize",
    "distill",
    "classify",
)
type Capability = Literal["tools", "json", "vision", "reasoning"]
CAPABILITIES: tuple[Capability, ...] = ("tools", "json", "vision", "reasoning")


@dataclass(frozen=True, slots=True)
class Conditions:
    capabilities: frozenset[str] = frozenset()
    max_cost_per_call: Decimal | None = None
    min_quota_headroom: Decimal | None = None
    """Percent that must remain in every provider window, e.g. 10 skips above 90% used."""
    avoid_peak: bool = False
    projects: tuple[str, ...] = ()
    """Scope prefixes the binding may serve; empty serves every project."""


@dataclass(frozen=True, slots=True)
class Binding:
    account_id: UUID
    model: str
    conditions: Conditions = field(default_factory=Conditions)


@dataclass(frozen=True, slots=True)
class WindowView:
    kind: str
    used: Decimal | None
    limit: Decimal | None
    unit: str
    status: Literal["ok", "near", "limited"]


@dataclass(frozen=True, slots=True)
class Situation:
    """What the router knows about one call when it filters bindings."""

    needs: frozenset[str]
    scope_id: str | None
    peak: Mapping[UUID, bool]
    windows: Mapping[UUID, Sequence[WindowView]]
    capabilities: Mapping[tuple[UUID, str], frozenset[str]]
    estimates: Mapping[tuple[UUID, str], Decimal | None]


def resolve(profile: str, layers: Sequence[Mapping[str, Sequence[Binding]]]) -> list[Binding]:
    """The most specific layer that defines the profile wins (instance → … → task)."""
    for layer in reversed(layers):
        if profile in layer:
            return list(layer[profile])
    return []


def _in_project(scope_id: str | None, prefixes: Sequence[str]) -> bool:
    if not prefixes:
        return True
    if scope_id is None:
        return False
    return any(scope_id == p or scope_id.startswith(p.rstrip("/") + "/") for p in prefixes)


def skip_reason(binding: Binding, situation: Situation) -> str | None:
    """Why a binding cannot serve this call, or ``None`` when it can."""
    key = (binding.account_id, binding.model)
    rules = binding.conditions
    offered = situation.capabilities.get(key, frozenset())
    if not (situation.needs | rules.capabilities) <= offered:
        return "capability"
    if not _in_project(situation.scope_id, rules.projects):
        return "project"
    if rules.avoid_peak and situation.peak.get(binding.account_id, False):
        return "peak"
    windows = situation.windows.get(binding.account_id, ())
    if any(window.status == "limited" for window in windows):
        return "quota"
    if rules.min_quota_headroom is not None:
        ceiling = Decimal(100) - rules.min_quota_headroom
        for window in windows:
            if window.unit == "percent" and window.used is not None and window.used > ceiling:
                return "quota"
    estimate = situation.estimates.get(key)
    if (
        rules.max_cost_per_call is not None
        and estimate is not None
        and estimate > rules.max_cost_per_call
    ):
        return "cost"
    return None


def order(bindings: Sequence[Binding], sticky: tuple[UUID, str] | None) -> list[Binding]:
    """Keep the profile's order, but try the binding last used for this key first."""
    first = [b for b in bindings if (b.account_id, b.model) == sticky]
    return first + [b for b in bindings if (b.account_id, b.model) != sticky]


def capabilities_of(info: Mapping[str, object]) -> frozenset[str]:
    """Catalog ``info`` booleans that the router understands."""
    return frozenset(name for name in CAPABILITIES if info.get(name) is True)
