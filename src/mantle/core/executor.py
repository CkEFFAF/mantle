"""Canonical executor descriptions and compatibility with pre-0076 bot settings."""

from collections.abc import Sequence
from uuid import UUID

from .protocol import JsonObject


def to_executor(runtime: JsonObject) -> JsonObject:
    """Upgrade only known execution kinds. Unknown values must not select a paid model."""
    normalized = dict(runtime)
    kind = normalized.get("kind")
    if kind == "native":
        normalized.setdefault("profile", "chat")
    elif kind in ("local_agent", "acp"):
        normalized["kind"] = "local_agent"
        normalized.setdefault("fallback", "wait")
        if normalized["fallback"] not in ("native", "wait"):
            raise ValueError("Unsupported executor fallback")
    else:
        raise ValueError("Unsupported bot executor")
    return normalized


def to_runtime(executor: JsonObject) -> JsonObject:
    """Keep existing consumers and sealed action inverses compatible, including omitted defaults."""
    legacy = to_executor(executor)
    if legacy["kind"] == "native":
        if legacy["profile"] == "chat":
            legacy.pop("profile")
    else:
        legacy["kind"] = "acp"
        if legacy["fallback"] == "wait":
            legacy.pop("fallback")
    return legacy


def in_placement(device: UUID, home: UUID | None, allowed: Sequence[UUID]) -> bool:
    """An explicit allowlist always takes precedence over the preferred host."""
    return device in allowed if allowed else home == device


def legacy_agent(runtime: JsonObject, home: UUID | None, allowed: Sequence[UUID]) -> bool:
    """Only old ACP settings without placement can keep running on their named host."""
    return (
        runtime.get("kind") == "acp" and not allowed and home is None and "fallback" not in runtime
    )


def may_launch(
    runtime: JsonObject, device: UUID, home: UUID | None, allowed: Sequence[UUID]
) -> bool:
    return (
        runtime.get("kind") in ("acp", "local_agent")
        and str(runtime.get("device_id")) == str(device)
        and (in_placement(device, home, allowed) or legacy_agent(runtime, home, allowed))
    )


def agent_choice(runtime: JsonObject) -> JsonObject:
    """The model and thinking level the owner chose for a local agent, for ``agent.run``."""
    return {k: v for k in ("model", "effort") if isinstance(v := runtime.get(k), str) and v}
