"""Canonical executor descriptions and compatibility with pre-0076 bot settings."""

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
