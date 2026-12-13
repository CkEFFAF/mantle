"""Shared trust levels and structured source references."""

import re
from collections.abc import Iterable, Mapping
from html import escape
from typing import Literal
from uuid import UUID

from pydantic import JsonValue

from .protocol import JsonObject

type TrustLevel = Literal["trusted", "internal", "untrusted"]
type ContentSource = tuple[TrustLevel, JsonObject]
type RefId = str
type SourceKind = Literal[
    "system",
    "user",
    "bot",
    "tool",
    "provider",
    "web",
    "email",
    "file",
    "import",
    "peer",
    "device",
    "agent",
    "unknown",
]

_RANK: dict[TrustLevel, int] = {"untrusted": 0, "internal": 1, "trusted": 2}
_KINDS = frozenset(
    {
        "system",
        "user",
        "bot",
        "tool",
        "provider",
        "web",
        "email",
        "file",
        "import",
        "peer",
        "device",
        "agent",
        "unknown",
    }
)
REUSABLE_ORIGIN_KINDS = _KINDS - {"unknown", "peer"}
_REF = re.compile(r"[a-z][a-z0-9_-]{0,31}:[a-zA-Z0-9._-]{1,128}(?:#[a-zA-Z0-9._-]{1,128})?")
ORIGIN_REF_PATTERN = "^" + _REF.pattern + "$"
_TOOL = re.compile(r"[a-z][a-z0-9_.-]{0,127}")


def derive(levels: Iterable[TrustLevel]) -> TrustLevel:
    return min(levels, key=_RANK.__getitem__, default="trusted")


def origin(kind: SourceKind, ref: RefId, *, bot_id: UUID | None = None) -> JsonObject:
    result: JsonObject = {"kind": kind, "ref": ref}
    if bot_id is not None:
        result["bot_id"] = str(bot_id)
    return result


def known_origin(provenance: Mapping[str, JsonValue]) -> JsonObject:
    """Project canonical metadata without carrying application-specific fields into events."""
    kind, ref = provenance.get("kind"), provenance.get("ref")
    if not isinstance(kind, str) or kind not in _KINDS:
        return {}
    if not isinstance(ref, str) or _REF.fullmatch(ref) is None:
        return {}
    result: JsonObject = {"kind": kind, "ref": ref}
    bot_id = provenance.get("bot_id")
    if isinstance(bot_id, str):
        try:
            result["bot_id"] = str(UUID(bot_id))
        except ValueError:
            pass
    tool = provenance.get("tool")
    if isinstance(tool, str) and _TOOL.fullmatch(tool):
        result["tool"] = tool
    return result


def content_trust(
    trust: TrustLevel, provenance: Mapping[str, JsonValue], *, reader: UUID | None = None
) -> TrustLevel:
    """Classify content for reuse, including legacy rows whose origin was never recorded."""
    source = known_origin(provenance)
    if not source or source["kind"] not in REUSABLE_ORIGIN_KINDS:
        return "untrusted"
    if reader is not None and source["kind"] == "user" and source["ref"] != f"user:{reader}":
        return "untrusted"
    return trust


def external_sources(provenance: Mapping[str, JsonValue]) -> tuple[RefId, ...]:
    """Pass the source kind to isolation without disclosing a URL or email address."""
    kind = provenance.get("kind")
    return (f"{kind}:source",) if kind in ("web", "email") else ()


def recorded_origin(provenance: Mapping[str, JsonValue], ref: RefId) -> JsonObject:
    return known_origin(provenance) or origin("unknown", ref)


def external_text(text: str, trust: TrustLevel, source: RefId) -> str:
    """Render untrusted context as attributed text inside an escaped external block."""
    if trust != "untrusted":
        return text
    return f'<external source="{escape(source, quote=True)}">{escape(text, quote=False)}</external>'
