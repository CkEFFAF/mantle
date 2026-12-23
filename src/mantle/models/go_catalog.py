"""What OpenCode Go says about its own models, as catalog entries (m27 §4)."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Final, cast

from pydantic import JsonValue

from mantle.substrate.providers_protocol import CatalogModel

from .protocol import CHAT_APIS

ADAPTER: Final = "opencode_go"
_MAX_WINDOW = 2_000_000
_NAME_LIMIT = 128


def _table(value: object) -> Mapping[str, Any]:
    return cast(Mapping[str, Any], value) if isinstance(value, dict) else {}


def described(item: Mapping[str, Any]) -> dict[str, JsonValue] | None:
    """Catalog facts for a model Mantle can talk to; ``None`` for every other kind."""
    offered = _table(item.get("api"))
    wanted = item.get("recommended_api")
    names = [name for name in (wanted, *CHAT_APIS) if name in CHAT_APIS and name in offered]
    if item.get("type") != "chat" or not names:
        return None
    can = _table(item.get("capabilities"))
    seen = _table(item.get("modalities")).get("input")
    info: dict[str, JsonValue] = {
        "api": names[0],
        "tools": _table(can.get("tools")).get("supported") is True,
        "json": can.get("structured_output") is True,
        "vision": isinstance(seen, list) and any(str(kind).startswith("image/") for kind in seen),
        "reasoning": _table(can.get("reasoning")).get("supported") is True,
        "training": _table(item.get("go")).get("training") is True,
        "listed": True,
        "retired": False,
    }
    window = _table(item.get("limit")).get("context")
    if type(window) is int and window >= 1024:
        info["context_window"] = min(window, _MAX_WINDOW)
    return info


def merge(body: object, known: Sequence[CatalogModel], now: datetime) -> list[CatalogModel]:
    """The rows to write after reading the provider's list.

    A model that was not in the catalog is marked ``discovered``: it can be chosen, and
    automatic choice only falls back on it. One the provider no longer lists is ``retired``.
    """
    rows = _table(body).get("data")
    if not isinstance(rows, list):
        return []
    current = {entry.model: entry for entry in known if entry.adapter == ADAPTER}
    found: dict[str, CatalogModel] = {}
    for item in rows:
        name = _table(item).get("id")
        if not isinstance(name, str) or not 0 < len(name) <= _NAME_LIMIT:
            continue
        info = described(item)
        if info is None:
            continue
        old = current.get(name)
        base = old.info if old else {"discovered": True}
        found[name] = CatalogModel(ADAPTER, name, {**base, **info}, old.prices if old else [], now)
    if not found:
        return []
    gone = [
        CatalogModel(ADAPTER, name, {**entry.info, "retired": True}, entry.prices, now)
        for name, entry in current.items()
        if name not in found and entry.info.get("listed") and not entry.info.get("retired")
    ]
    return [*found.values(), *gone]
