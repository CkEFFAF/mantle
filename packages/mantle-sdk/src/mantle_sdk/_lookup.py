"""Strict wire checks for the bounded, read-only research archive."""

from __future__ import annotations

import re
from typing import Any

from ._run import MantleError

_ID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_SCOPE = re.compile(rf"user:{_ID}/(?:domain:research/)?project:[a-z0-9-]{{1,64}}")
_SEARCH = ("idea", "variant", "finding", "claim", "doc")
LINK_KINDS = (*_SEARCH, "run", "baseline", "board", "snapshot", "report", "queue_item")
_FIELDS = {"kind", "id", "code", "title", "status", "summary", "idea_id", "rel"}
_RELS = (
    "source",
    "evidence",
    "derived_from",
    "uses_code",
    "baseline_of",
    "resolves",
    "embeds",
    "mentions",
)


def _id(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(_ID, value) is not None


def _text(value: object, limit: int) -> bool:
    if not isinstance(value, str) or len(value) > limit or "\0" in value:
        return False
    try:
        value.encode()
    except UnicodeError:
        return False
    return True


def validate_scope(scope: str) -> None:
    if not isinstance(scope, str) or not _SCOPE.fullmatch(scope):
        raise MantleError("Expected an owned research project scope")


def validate(scope: str, operation: str, arguments: dict[str, Any]) -> None:
    validate_scope(scope)
    if operation == "research.ideas" and not arguments:
        return
    if operation == "research.search":
        if set(arguments) == {"q"} and _text(arguments["q"], 200) and arguments["q"].strip():
            return
    if _id(arguments.get("id")):
        if operation in ("research.idea", "research.variant", "research.backlinks") and set(
            arguments
        ) == {"id"}:
            return
        if (
            operation == "research.backlinks"
            and set(arguments) == {"id", "kind"}
            and arguments["kind"] in LINK_KINDS
        ):
            return
    raise MantleError("Invalid research lookup arguments")


def entries(
    reply: dict[str, Any], scope: str, operation: str, key: str | None
) -> list[dict[str, Any]]:
    items = reply.get("items")
    if (
        set(reply) != {"scope", "operation", "items"}
        or reply["scope"] != scope
        or reply["operation"] != operation
        or not isinstance(items, list)
        or len(items) > 30
        or (operation == "research.variant" and len(items) != 1)
        or (operation == "research.idea" and not items)
    ):
        raise MantleError("Invalid research lookup response")
    for index, row in enumerate(items):
        if (
            not isinstance(row, dict)
            or set(row) != _FIELDS
            or not _id(row["id"])
            or row["kind"] not in LINK_KINDS
            or not _text(row["code"], 64)
            or not _text(row["title"], 160)
            or not _text(row["summary"], 320)
            or not _text(row["status"], 64)
            or (row["idea_id"] is not None and not _id(row["idea_id"]))
            or (row["kind"] == "variant" and row["idea_id"] is None)
            or (operation == "research.backlinks" and row["rel"] not in _RELS)
            or (operation != "research.backlinks" and row["rel"] is not None)
            or (operation == "research.ideas" and row["kind"] != "idea")
            or (operation == "research.search" and row["kind"] not in _SEARCH)
            or (operation == "research.variant" and (row["kind"] != "variant" or row["id"] != key))
            or (
                operation == "research.idea"
                and (
                    (index == 0 and (row["kind"] != "idea" or row["id"] != key))
                    or (index > 0 and (row["kind"] != "variant" or row["idea_id"] != key))
                )
            )
        ):
            raise MantleError("Invalid research lookup entry")
    return items
