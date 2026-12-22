"""Files a bot changed on the owner's devices, gathered over a run for its reply (0015 §8)."""

from collections.abc import Iterable
from uuid import UUID

from pydantic import ValidationError

from mantle.core.protocol import JsonObject
from mantle.substrate.conversations_protocol import MAX_CHANGED, MAX_DIFF, ChangedFile

MAX_DIFFS = 48_000
"""Characters of diff kept with one message."""


def changed_file(device_id: UUID, raw: object) -> JsonObject | None:
    """One device report, checked: the device's own words never decide the shape of a message."""
    if not isinstance(raw, dict):
        return None
    diff = raw.get("diff")
    text = diff.replace("\x00", "\ufffd") if isinstance(diff, str) and diff else None
    try:
        item = ChangedFile(
            device_id=device_id,
            path=raw.get("path"),  # type: ignore[arg-type]
            op=raw.get("op"),  # type: ignore[arg-type]
            added=raw.get("added"),
            removed=raw.get("removed"),
            diff=text[:MAX_DIFF] if text else None,
            cut=True if raw.get("cut") is True or (text and len(text) > MAX_DIFF) else None,
        )
    except ValidationError:
        return None
    return item.model_dump(mode="json", exclude_none=True)


def changed_files(device_id: UUID, raw: object) -> list[JsonObject]:
    if not isinstance(raw, list):
        return []
    found = (changed_file(device_id, item) for item in raw[:MAX_CHANGED])
    return [item for item in found if item is not None]


def _number(value: object) -> int:
    return value if isinstance(value, int) else 0


def _joined(old: JsonObject, new: JsonObject) -> JsonObject:
    """Two separate writes of one file in the same run."""
    merged = {**old, **new}
    if old["op"] == "create" and new["op"] == "edit":
        merged["op"] = "create"
    for name in ("added", "removed"):
        if name in old or name in new:
            merged[name] = _number(old.get(name)) + _number(new.get(name))
    diffs = [str(item["diff"]) for item in (old, new) if item.get("diff")]
    if diffs:
        merged["diff"] = "\n".join(diffs)
    if old.get("cut") or new.get("cut"):
        merged["cut"] = True
    return merged


class FileChanges:
    def __init__(self) -> None:
        self._items: dict[tuple[str, str], JsonObject] = {}

    def add(self, items: object, *, total: bool = False) -> None:
        """``total``: the report already covers everything so far, so it replaces the last one."""
        if not isinstance(items, Iterable):
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            key = (str(item.get("device_id")), str(item.get("path")))
            old = self._items.get(key)
            if old is not None:
                self._items[key] = {**old, **item} if total else _joined(old, item)
            elif len(self._items) < MAX_CHANGED:
                self._items[key] = dict(item)

    def take(self) -> list[JsonObject]:
        """The content block for the next reply, or nothing; starts over afterwards."""
        items, left = [], MAX_DIFFS
        for item in self._items.values():
            diff = item.get("diff")
            if isinstance(diff, str):
                if len(diff) > min(left, MAX_DIFF):
                    kept = diff[: min(left, MAX_DIFF)].rpartition("\n")[0]
                    item = {**item, "diff": kept, "cut": True}
                    if not kept:
                        del item["diff"]
                left -= len(str(item.get("diff", "")))
            items.append(item)
        self._items.clear()
        return [{"type": "files", "items": items}] if items else []  # type: ignore[dict-item]


__all__ = ["FileChanges", "changed_file", "changed_files"]
