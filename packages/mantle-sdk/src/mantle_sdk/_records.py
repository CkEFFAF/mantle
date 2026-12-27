"""Local validation for experiment records. Never echo config or notes in errors."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from ._research import redact
from ._run import MantleError

_SPEC = {"metrics", "primary", "baselines", "figures", "params", "remove", "eval_set", "score"}
_LIMITS = {"rationale": 2000, "hypothesis": 1000, "analysis": 4000}


def text(value: str, limit: int, *, required: bool = False) -> str:
    if (
        not isinstance(value, str)
        or len(value) > limit
        or (required and not value.strip())
        or "\0" in value
    ):
        raise MantleError("Invalid record text")
    try:
        value.encode()
    except UnicodeError:
        raise MantleError("Invalid record text") from None
    return value


def object_body(value: Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(value, Mapping):
        body = dict(value)
        try:
            json.dumps(body, allow_nan=False, ensure_ascii=False).encode()
            if redact(body) != body:
                raise MantleError("Remove sensitive fields from the record")
            return body
        except (ValueError, TypeError, RecursionError):
            pass
    raise MantleError("Expected a JSON object for the record")


def _expected(value: Any) -> bool:
    """``"up"``, or an object with ``dir``, ``min`` or ``max``."""
    ways = ("up", "down", "flat", "hold")
    if not isinstance(value, dict):
        return value in ways
    return (
        not set(value) - {"dir", "role", "min", "max", "against", "why"}
        and bool(set(value) & {"dir", "min", "max"})
        and value.get("dir", "up") in ways
        and value.get("role", "main") in ("main", "target", "locate", "guard")
    )


def notes_body(notes: Mapping[str, Any], *, derive: bool = False) -> dict[str, Any]:
    data = object_body(notes)
    if (
        (not data and not derive)
        or (derive and "analysis" in data)
        or set(data) - {*_LIMITS, "expect", "decided_from", "decision"}
    ):
        raise MantleError("Invalid record notes")
    for key, limit in _LIMITS.items():
        if key in data:
            text(data[key], limit)
    expected = data.get("expect", {})
    if (
        not isinstance(expected, dict)
        or len(expected) > 20
        or not all(_expected(value) for value in expected.values())
    ):
        raise MantleError("Invalid expected metric directions")
    decision = data.get("decision", {"do": "keep"})
    if (
        not isinstance(decision, dict)
        or set(decision) - {"do", "why"}
        or decision.get("do") not in ("keep", "drop", "retest", "combine")
    ):
        raise MantleError("Invalid decision: do is keep, drop, retest or combine")
    refs = data.get("decided_from", [])
    if not isinstance(refs, list) or len(refs) > 10:
        raise MantleError("Invalid record sources")
    for item in refs:
        if (
            not isinstance(item, dict)
            or set(item) != {"kind", "id"}
            or item["kind"]
            not in ("finding", "message", "doc", "run", "variant", "report", "claim", "paper")
            or not isinstance(item["id"], str)
        ):
            raise MantleError("Invalid record source")
        try:
            UUID(item["id"])
        except ValueError:
            raise MantleError("Invalid record source ID") from None
    return data


def spec_body(spec: Mapping[str, Any]) -> dict[str, Any]:
    data = object_body(spec)
    if set(data) - _SPEC:
        raise MantleError("Invalid record template")
    return data


def versioned(
    body: dict[str, Any], version: int | None, create_only: bool = False
) -> dict[str, Any]:
    if type(create_only) is not bool or (create_only and version is not None):
        raise MantleError("Choose create_only or a positive version")
    if create_only:
        body["create_only"] = True
    if version is not None:
        if type(version) is not int or version < 1:
            raise MantleError("Expected a positive record version")
        body["version"] = version
    return body


def check_update(reply: dict[str, Any], field: str, *, allow_empty: bool = False) -> dict[str, Any]:
    version = reply.get("version")
    if (
        set(reply) != {field, "version"}
        or not isinstance(reply[field], dict)
        or not ((allow_empty and version is None) or (type(version) is int and version >= 1))
    ):
        raise MantleError("Invalid record version response")
    return reply
