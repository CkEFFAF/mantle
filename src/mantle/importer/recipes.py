"""Convert assistant exports to the private, redacted mantle-import/v1 stream."""

import hashlib
import re
import zlib
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO, cast
from zipfile import BadZipFile

from ijson.common import JSONError  # type: ignore[import-untyped]

from mantle.substrate.imports_protocol import (
    ArchiveMessage,
    Entity,
    FactKind,
    ImportErrorCode,
    RecipeName,
)

from .streams import Raw, checked_zip, objects

_FIELDS = re.compile(
    r"""(?ix)(?<!\w)(?:api[_ -]?key|access[_ -]?token|refresh[_ -]?token|authorization|"""
    r"""password|passwd|secret|token|口令|密码|密钥)["']?\s*[:=：]\s*"""
    r"""(?:"[^"\r\n]*"|'[^'\r\n]*'|(?:bearer\s+)?[^\s,;}]+)"""
)
_SECRET = re.compile(
    r"(?i)\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9_]{16,}|"
    r"github_pat_[A-Za-z0-9_]{12,}|(?:AKIA|ASIA)[A-Z0-9]{16}|bearer\s+\S+|"
    r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)"
)
_PEM = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)", re.S
)
_CHAT = re.compile(r"conversations(?:[-_]\d+)?\.json", re.I)
KNOWN = {
    "id",
    "uuid",
    "title",
    "name",
    "conversation_id",
    "mapping",
    "current_node",
    "chat_messages",
    "created_at",
    "updated_at",
    "create_time",
    "update_time",
    "project_uuid",
    "project_id",
    "project",
    "type",
    "kind",
    "original_id",
    "messages",
    "text",
    "content",
    "at",
    "fact_kind",
    "custom_instructions",
    "summary",
    "account",
    "docs",
    "documents",
    "memory",
    "description",
    "instructions",
    "source",
    "role",
    "author",
    "attachments",
    "parent",
    "parent_message_uuid",
    "timestamp",
    "sender",
    "metadata",
    "files",
    "children",
    "message",
    "index",
    "model_slug",
    "is_archived",
    "is_starred",
    "gizmo_id",
    "status",
    "recipient",
    "weight",
    "end_turn",
    "channel",
    "parts",
    "is_hidden",
    "hidden",
    "format",
    "recipe",
}


def redact(value: str) -> str:
    return _SECRET.sub(
        "[redacted]", _FIELDS.sub("[redacted]", _PEM.sub("[redacted]", value.replace("\x00", "")))
    )


def _str(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _map(value: object) -> Raw:
    return cast(Raw, value) if isinstance(value, dict) else {}


def _items(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _key(value: object) -> str:
    key = str(value).strip() if isinstance(value, (int, str)) else ""
    if len(key) > 180 or (key and redact(key) != key):
        return "sha256-" + hashlib.sha256(key.encode()).hexdigest()
    return key


def _id(row: Raw, fallback: str) -> str:
    return (
        _key(
            row.get("original_id") or row.get("uuid") or row.get("id") or row.get("conversation_id")
        )
        or fallback
    )


def _date(row: Raw, fallback: datetime) -> datetime:
    value = next(
        (
            row[k]
            for k in ("at", "created_at", "create_time", "timestamp")
            if row.get(k) is not None
        ),
        None,
    )
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000 if value > 10**11 else value, UTC)
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value)
            return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except (ValueError, OverflowError, OSError):
        pass
    return fallback


def _text(row: Raw) -> str:
    value = (
        row.get("text") or row.get("content") or row.get("memory") or row.get("custom_instructions")
    )
    if isinstance(value, dict):
        value = value.get("parts", value.get("text"))
    if isinstance(value, list):
        value = "\n".join(_str(part) or _str(_map(part).get("text")) for part in value)
    return redact(_str(value))


def _branch(row: Raw) -> Iterator[tuple[str, Raw]]:
    nodes = _map(row.get("mapping"))
    current = _str(row.get("current_node"))
    seen = set()
    lineage = []
    while current:
        if current in seen or current not in nodes:
            raise ImportErrorCode("invalid_branch")
        seen.add(current)
        node = _map(nodes[current])
        message = _map(node.get("message"))
        if message:
            lineage.append((current, message))
        current = _str(node.get("parent"))
    yield from reversed(lineage)


def _conversation(
    row: Raw,
    recipe: RecipeName,
    identity: str,
    project: str | None,
    at: datetime,
    skipped: Counter[str],
) -> Iterator[Entity]:
    messages = []
    previous = None
    seen = set()
    if recipe == "chatgpt":
        source = _branch(row)
    else:
        source = (
            (str(i), _map(msg))
            for i, msg in enumerate(_items(row.get("chat_messages", row.get("messages"))))
        )
    for key, msg in source:
        skipped["unknown_fields"] += len(msg.keys() - KNOWN)
        meta = _map(msg.get("metadata"))
        author = _map(msg.get("author"))
        role = msg.get("role") or msg.get("sender") or author.get("role")
        if role == "human":
            role = "user"
        if (
            role not in ("user", "assistant")
            or msg.get("is_hidden")
            or msg.get("hidden")
            or meta.get("is_visually_hidden_from_conversation")
            or meta.get("is_hidden")
            or msg.get("recipient") not in (None, "all", "")
        ):
            skipped["hidden_or_other_role"] += 1
            continue
        content = _text(msg)
        attachments = []
        for part in (
            _items(msg.get("attachments"))
            + _items(msg.get("files"))
            + _items(meta.get("attachments"))
        ):
            record = _map(part)
            ref = _key(record.get("id") or record.get("file_name") or record.get("name") or part)
            if ref:
                attachments.append(ref)
        if not content and not attachments:
            skipped["empty"] += 1
            continue
        if len(content) > 100000 or len(content.encode()) > 220000:
            skipped["message_too_large"] += 1
            continue
        mid = _id(msg, key)
        if mid in seen:
            skipped["duplicate_message"] += 1
            continue
        seen.add(mid)
        parent = (
            previous
            if recipe == "chatgpt"
            else _key(msg.get("parent") or msg.get("parent_message_uuid")) or None
        )
        messages.append(
            ArchiveMessage(
                original_id=mid,
                role="user" if role == "user" else "assistant",
                text=content,
                created_at=_date(msg, at),
                parent=parent,
                attachments=attachments[:32],
            )
        )
        previous = mid
    if not messages:
        skipped["empty_conversation"] += 1
        return
    yield Entity(
        kind="conversation",
        original_id=identity,
        project=project,
        at=at,
        title=redact(_str(row.get("title") or row.get("name")))[:200] or "Imported conversation",
        messages=messages,
    )


def _entities(
    row: Raw, recipe: RecipeName, kind: str, number: int, now: datetime, skipped: Counter[str]
) -> Iterator[Entity]:
    identity = _id(row, f"{kind}-{number}")
    project = _key(row.get("project_uuid") or row.get("project_id") or row.get("project")) or None
    at = _date(row, now)
    skipped["unknown_fields"] += len(row.keys() - KNOWN)
    if kind == "source":
        return
    if kind == "conversation":
        yield from _conversation(row, recipe, identity, project, at, skipped)
        return
    if kind == "project":
        for i, item in enumerate(_items(row.get("docs") or row.get("documents"))):
            doc = _map(item)
            yield from _entities(
                {**doc, "project_id": identity, "original_id": _id(doc, f"{identity}-{i}")},
                recipe,
                "document",
                number,
                at,
                skipped,
            )
        return
    if kind not in ("memory", "document"):
        skipped["unknown_entity"] += 1
        return
    text = _text(row)
    if not text or len(text) > (4000 if kind == "memory" else 20000):
        skipped["invalid_text"] += 1
        return
    fact_kind = row.get("fact_kind", row.get("kind"))
    if fact_kind not in ("profile", "preference", "fact", "todo", "decision"):
        fact_kind = "preference"
    title = redact(_str(row.get("title") or row.get("name")))[:200] or "Imported note"
    yield Entity(
        kind="memory" if kind == "memory" else "document",
        title=title,
        original_id=identity,
        project=project,
        text=text,
        fact_kind=cast(FactKind, fact_kind),
        at=at,
    )


class Archive:
    def __init__(self, path: Path, now: datetime):
        self.path = path
        self.now = now
        self.skipped: Counter[str] = Counter()
        self.recipe: RecipeName | None = None

    def _zip(self) -> Iterator[Entity]:
        with checked_zip(self.path) as (archive, entries):
            number = 0
            for info in entries:
                name = info.filename.split("/")[-1].lower()
                kind = {
                    "projects.json": "project",
                    "memories.json": "memory",
                    "custom_instructions.json": "memory",
                }.get(name)
                if _CHAT.fullmatch(name):
                    kind = "conversation"
                if not kind:
                    if not info.is_dir():
                        self.skipped["other_files"] += 1
                    continue
                with archive.open(info) as stream:
                    for row in objects(
                        cast(BinaryIO, stream), lines=name == "custom_instructions.json"
                    ):
                        number += 1
                        found: RecipeName = (
                            "claude" if "chat_messages" in row or kind == "project" else "chatgpt"
                        )
                        # A neutral memories.json may precede the identifying files.
                        if kind != "memory":
                            if (self.recipe and self.recipe != found) or (
                                kind == "conversation"
                                and not ("chat_messages" in row or "mapping" in row)
                            ):
                                raise ImportErrorCode("invalid_format")
                            self.recipe = found
                        yield from _entities(
                            row, self.recipe or found, kind, number, self.now, self.skipped
                        )
            if self.recipe is None:
                self.recipe = "chatgpt"

    def parse(self) -> Iterator[Entity]:
        try:
            with self.path.open("rb") as stream:
                magic = stream.read(4)
                if magic.startswith(b"PK"):
                    yield from self._zip()
                else:
                    stream.seek(0)
                    rows = objects(stream, lines=True)
                    header = next(rows, {})
                    if header.get("format") != "mantle-import/v1" or header.get(
                        "recipe", "mantle"
                    ) not in ("mantle", "octopus"):
                        raise ImportErrorCode("invalid_format")
                    self.recipe = "octopus" if header.get("recipe") == "octopus" else "mantle"
                    for number, row in enumerate(rows, 1):
                        yield from _entities(
                            row, self.recipe, _str(row.get("type")), number, self.now, self.skipped
                        )
        except ImportErrorCode:
            raise
        except (
            JSONError,
            BadZipFile,
            ValueError,
            OverflowError,
            UnicodeError,
            EOFError,
            zlib.error,
            NotImplementedError,
        ):
            raise ImportErrorCode("invalid_format") from None
