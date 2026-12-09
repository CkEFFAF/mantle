"""Shared inventory validation and canonical digest for enrollment and reports."""

import json
from collections.abc import Sequence
from hashlib import sha256

from pydantic import JsonValue

type JsonObject = dict[str, JsonValue]

INVENTORY_CATEGORIES = frozenset(
    {
        "system",
        "processor_memory",
        "storage",
        "accelerators",
        "environment",
        "browsers",
        "agents_models",
        "display_power",
        "network",
    }
)
MAX_INVENTORY_BYTES = 256 * 1024


def inventory_digest(data: JsonObject, excluded: Sequence[str]) -> bytes:
    omitted = set(excluded)
    if (
        not (data.keys() | omitted) <= INVENTORY_CATEGORIES
        or len(omitted) != len(excluded)
        or data.keys() & omitted
        or any(not isinstance(value, dict) for value in data.values())
    ):
        raise ValueError("Inventory categories or exclusions are invalid")
    snapshot = {"data": data, "excluded": sorted(omitted)}
    try:
        encoded = json.dumps(
            snapshot, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf-8")
    except (RecursionError, ValueError):
        raise ValueError("Inventory must contain valid JSON data") from None
    if len(encoded) > MAX_INVENTORY_BYTES:
        raise ValueError("Inventory exceeds the maximum size")
    return sha256(encoded).digest()
