"""Which files a bot changed on this device, with a readable diff (0015 §8).

An agent names the files its edit tools touch. The first time a file is named its text is
kept, so the report compares the file before the run with the file after it, whatever the
number of edits in between. Files the device cannot read as text are reported by name.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

MAX_FILES = 50
MAX_BYTES = 1024 * 1024
MAX_DIFF = 12_000
MAX_DIFFS = 40_000
"""Characters of diff in one report: it is stored with the bot's message."""
_LINE = 400
_COMPARE = 3000
"""Longer changed regions are shown as removed and added, without comparing line by line."""
_KINDS = frozenset({"edit", "delete", "move"})


class _Unknown:
    pass


UNKNOWN = _Unknown()
type Text = str | None | _Unknown
"""``None`` is a file that does not exist; ``UNKNOWN`` one that is not readable text."""


def read_text(path: Path) -> Text:
    try:
        if not path.exists():
            return None
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            return UNKNOWN
        return as_text(path.read_bytes())
    except (OSError, ValueError):
        return UNKNOWN


def as_text(data: bytes) -> Text:
    if len(data) > MAX_BYTES or b"\0" in data:
        return UNKNOWN
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return UNKNOWN


def compare(old: str, new: str, limit: int = MAX_DIFF) -> tuple[int, int, str, bool]:
    """Added lines, removed lines, unified hunks, and whether the hunks were cut short."""
    a, b = old.splitlines(), new.splitlines()
    head = 0
    while head < min(len(a), len(b)) and a[head] == b[head]:
        head += 1
    tail = 0
    while tail < min(len(a), len(b)) - head and a[-1 - tail] == b[-1 - tail]:
        tail += 1
    middle_a, middle_b = a[head : len(a) - tail], b[head : len(b) - tail]
    if max(len(middle_a), len(middle_b)) > _COMPARE:
        blocks = [("replace", 0, len(middle_a), 0, len(middle_b))]
    else:
        blocks = [
            code
            for code in SequenceMatcher(None, middle_a, middle_b, autojunk=False).get_opcodes()
            if code[0] != "equal"
        ]
    changes = [(i + head, j + head, k + head, m + head) for _, i, j, k, m in blocks]
    added = sum(m - k for _, _, k, m in changes)
    removed = sum(j - i for i, j, _, _ in changes)
    groups: list[list[tuple[int, int, int, int]]] = []
    for change in changes:
        if groups and change[0] - groups[-1][-1][1] <= 6:
            groups[-1].append(change)
        else:
            groups.append([change])
    out: list[str] = []
    size, cut = 0, False
    for group in groups:
        first, last = group[0], group[-1]
        start_a, start_b = max(0, first[0] - 3), max(0, first[2] - 3)
        end_a, end_b = min(len(a), last[1] + 3), min(len(b), last[3] + 3)
        lines = [f"@@ -{start_a + 1},{end_a - start_a} +{start_b + 1},{end_b - start_b} @@"]
        at = start_a
        for i, j, k, m in group:
            lines += [" " + line for line in a[at:i]]
            lines += ["-" + line for line in a[i:j]]
            lines += ["+" + line for line in b[k:m]]
            at = j
        lines += [" " + line for line in a[at:end_a]]
        for line in lines:
            shown = line if len(line) <= _LINE else line[:_LINE] + "…"
            if size + len(shown) + 1 > limit:
                cut = True
                break
            out.append(shown)
            size += len(shown) + 1
        if cut:
            break
    return added, removed, "\n".join(out), cut


def describe(path: str, before: Text, after: Text, limit: int = MAX_DIFF) -> dict[str, object]:
    op = "create" if before is None else "delete" if after is None else "edit"
    item: dict[str, object] = {"path": path, "op": op}
    if isinstance(before, _Unknown) or isinstance(after, _Unknown):
        return item
    added, removed, diff, cut = compare(before or "", after or "", limit)
    item.update({"added": added, "removed": removed})
    if diff:
        item["diff"] = diff
    if cut:
        item["cut"] = True
    return item


@dataclass(slots=True)
class _Call:
    kind: str = ""
    paths: list[str] = field(default_factory=list)
    diffs: list[tuple[str, str | None, str]] = field(default_factory=list)


@dataclass(slots=True)
class ChangeLog:
    cwd: Path
    inside: Callable[[object], Path]
    _calls: dict[str, _Call] = field(default_factory=dict)
    _before: dict[Path, Text] = field(default_factory=dict)
    _touched: dict[Path, None] = field(default_factory=dict)
    _said: dict[Path, list[tuple[str | None, str]]] = field(default_factory=dict)

    def _path(self, raw: str) -> Path | None:
        path = Path(raw).expanduser()
        try:
            return self.inside(str(path if path.is_absolute() else self.cwd / path))
        except Exception:  # noqa: BLE001 - outside the granted folder: not this bot's to show.
            return None

    def wrote(self, path: Path, before: Text) -> None:
        """A write through Mantle's own file method, reported before it happens."""
        self._before.setdefault(path, before)
        self._touch(path)

    def _touch(self, path: Path) -> None:
        if path in self._touched or len(self._touched) < MAX_FILES:
            self._touched[path] = None

    def update(self, update: dict[str, Any]) -> list[dict[str, object]]:
        """Follow one ``tool_call`` or ``tool_call_update``; returns what a finished one changed."""
        key = str(update.get("toolCallId") or "")
        call = self._calls.setdefault(key, _Call())
        if isinstance(update.get("kind"), str):
            call.kind = update["kind"]
        locations, content = update.get("locations"), update.get("content")
        if isinstance(locations, list):
            call.paths = [
                str(place["path"])
                for place in locations
                if isinstance(place, dict) and place.get("path")
            ]
        if isinstance(content, list):
            call.diffs = [
                (str(part["path"]), old if isinstance(old, str) else None, new)
                for part in content
                if isinstance(part, dict) and part.get("type") == "diff" and part.get("path")
                for old, new in [(part.get("oldText"), str(part.get("newText") or ""))]
            ]
        if call.kind not in _KINDS and not call.diffs:
            return []
        named = dict.fromkeys([*call.paths, *(path for path, _, _ in call.diffs)])
        paths = {raw: path for raw in named if (path := self._path(raw)) is not None}
        for path in paths.values():
            if path not in self._before and len(self._before) < MAX_FILES:
                self._before[path] = read_text(path)
        status = update.get("status")
        if status not in ("completed", "failed"):
            return []
        self._calls.pop(key, None)
        if status == "failed":
            return []
        for raw, old, new in call.diffs:
            if raw in paths:
                self._said.setdefault(paths[raw], []).append((old, new))
        found = []
        for path in dict.fromkeys(paths.values()):
            self._touch(path)
            if (item := self._item(path, 0)) is not None:
                item.pop("diff", None)
                item.pop("cut", None)
                found.append(item)
        return found

    def _item(self, path: Path, limit: int) -> dict[str, object] | None:
        before, after = self._before.get(path, UNKNOWN), read_text(path)
        said = self._said.get(path, [])
        if before == after and isinstance(after, str):
            # The file was already changed when the agent named it: take its edits back out.
            for old, new in reversed(said):
                if old is None:
                    before = None if before == new else before
                elif isinstance(before, str) and new and new in before:
                    before = before.replace(new, old, 1)
        if before == after:
            return (
                None
                if before is None or isinstance(before, str)
                else describe(str(path), UNKNOWN, UNKNOWN)
            )
        return describe(str(path), before, after, limit)

    def report(self) -> list[dict[str, object]]:
        """Every file that differs from before the run, in the order they were first changed."""
        left, found = MAX_DIFFS, []
        for path in self._touched:
            item = self._item(path, min(MAX_DIFF, left))
            if item is not None:
                left -= len(str(item.get("diff", "")))
                found.append(item)
        return found


_MODES = frozenset({"create", "overwrite", "append"})


def text_change(path: Path, mode: object, before: bytes | None, data: bytes) -> dict[str, object]:
    """The report for one plain ``files.write``."""
    if mode not in _MODES:
        return {}
    old = None if before is None else as_text(before)
    new = as_text((before or b"") + data if mode == "append" else data)
    return describe(str(path), old, new)


__all__ = ["ChangeLog", "compare", "describe", "text_change"]
