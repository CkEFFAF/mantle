"""How far a task may go before Mantle stops it. The owner sets each one in Settings (0116)."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import NamedTuple, Protocol

from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork


class Span(NamedTuple):
    default: int
    least: int
    most: int


RANGES: Mapping[str, Span] = MappingProxyType(
    {
        "steps": Span(10_000, 10, 100_000),
        "tool_failures": Span(3, 2, 100),
        "agent_minutes": Span(60, 5, 1_440),
        "agent_requests": Span(50, 10, 2_000),
        "handoffs": Span(12, 1, 60),
        "wakes": Span(48, 1, 1_000),
    }
)
"""Also in the table's checks. A day is the longest a device lets one command run."""


class RunLimitsInvalid(ValueError):
    """A value is outside its range."""


class RunLimitsConflict(RuntimeError):
    """They were changed since they were read."""


@dataclass(frozen=True, slots=True)
class RunLimits:
    """Only against work that never ends. Budgets limit what it costs."""

    steps: int = RANGES["steps"].default
    """Model turns of a built-in bot in one run."""
    tool_failures: int = RANGES["tool_failures"].default
    """How often one tool may fail in a row."""
    agent_minutes: int = RANGES["agent_minutes"].default
    """How long a local agent may work in one run."""
    agent_requests: int = RANGES["agent_requests"].default
    """How often a local agent may ask the owner in one run."""
    handoffs: int = RANGES["handoffs"].default
    """How often bots may pass work on that began with one request."""
    wakes: int = RANGES["wakes"].default
    """How often in 24 hours work may start by itself: background commands for each bot,
    reminders for each project."""
    version: int = 0

    def __post_init__(self) -> None:
        for name, span in RANGES.items():
            if not span.least <= getattr(self, name) <= span.most:
                raise RunLimitsInvalid(name)


class RunLimitStore(Protocol):
    async def get(self, ctx: TenantContext, *, work: UnitOfWork | None = None) -> RunLimits: ...

    async def save(self, ctx: TenantContext, limits: RunLimits, now: datetime) -> RunLimits:
        """Replace all of them. ``limits.version`` is the version they were read at."""
        ...
