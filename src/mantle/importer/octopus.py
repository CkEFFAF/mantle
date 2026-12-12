"""Read one Octop 1.x owner's portable history. No connection to the target instance."""

import json
import os
from collections.abc import Iterator
from itertools import chain, groupby
from pathlib import Path
from typing import Any, BinaryIO

import psycopg
from psycopg.rows import dict_row

from mantle.substrate.imports_protocol import MAX_FILE, ImportErrorCode

from .recipes import _key, _str, _text, redact
from .streams import MAX_ENTITY, MAX_TOKEN, Raw

_OWNER = "SELECT 1 FROM public.users WHERE id=%s"
_HISTORY = """
    SELECT t.thread_id,t.title,t.created_at AS started,m.seq,m.message_id,
           m.role,m.created_at,CASE WHEN octet_length(m.message_json) <= 1048576
             THEN m.message_json END AS payload
    FROM public.threads t
    JOIN public.thread_messages m ON m.thread_id=t.thread_id
    WHERE t.user_id=%s AND m.role IN ('user','assistant')
    ORDER BY t.thread_id,m.seq
"""
_AGENTS = """
    SELECT agent_id,name,template_name,system_prompt,created_at FROM public.agents
    WHERE user_id=%s ORDER BY agent_id
"""
_DEVICES = """
    SELECT id,name,platform,created_at FROM public.devices
    WHERE owner_user_id=%s AND revoked_at IS NULL ORDER BY id
"""
_ROLES = {
    "coding": ("coding", "code", "engineer", "编程", "开发"),
    "research": ("research", "researcher", "科研", "研究"),
    "lab": ("lab", "experiment", "实验"),
    "writing": ("writing", "writer", "写作"),
    "schedule": ("calendar", "schedule", "日程"),
    "library": ("library", "librarian", "图书"),
    "ops": ("devops", "operations", "运维"),
}


def _template(template: object, name: object) -> str:
    label = (_str(template) or _str(name)).lower()
    return next((role for role, keys in _ROLES.items() if any(k in label for k in keys)), "general")


def _write(out: BinaryIO, obj: Raw) -> None:
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
    if len(data) > MAX_ENTITY or out.tell() + len(data) > MAX_FILE:
        raise ImportErrorCode("archive_limit")
    out.write(data)


def _messages(rows: Iterator[dict[str, Any]]) -> list[Raw]:
    size = 0
    messages: list[Raw] = []
    for row in rows:
        if not row["payload"]:
            raise ImportErrorCode("invalid_message")
        raw = json.loads(row["payload"])
        if not isinstance(raw, dict):
            raise ImportErrorCode("invalid_message")
        if raw.get("is_hidden") or raw.get("hidden") or raw.get("role", row["role"]) != row["role"]:
            continue
        text = _text(raw)
        if not text:
            continue
        if len(text) > 100000 or len(text.encode()) > 220000:
            raise ImportErrorCode("message_too_large")
        key = _key(row["message_id"]) or str(row["seq"])
        size += 1024 + len(text.encode()) + len(key.encode())
        if size > MAX_ENTITY:
            raise ImportErrorCode("archive_limit")
        messages.append({"id": key, "role": row["role"], "text": text, "at": row["created_at"]})
    return messages


def _export(conn: psycopg.Connection[dict[str, Any]], owner: int, out: BinaryIO) -> None:
    if conn.execute(_OWNER, (owner,)).fetchone() is None:
        raise ImportErrorCode("missing_owner")
    _write(out, {"format": "mantle-import/v1", "recipe": "octopus"})
    manifest = out.tell()
    with conn.cursor(name="mantle_history") as stream:
        stream.itersize = 16
        stream.execute(_HISTORY, (owner,))
        for key, rows in groupby(stream, lambda row: row["thread_id"]):
            first = next(rows)
            messages = _messages(chain((first,), rows))
            if messages:
                _write(
                    out,
                    {
                        "type": "conversation",
                        "id": _key(key),
                        "at": first["started"],
                        "title": redact(_str(first["title"]))[:200],
                        "messages": messages,
                    },
                )
    # These are inert personal notes. Credentials, roots and executable settings are never selected.
    with conn.cursor(name="mantle_agents") as agents:
        agents.itersize = 16
        agents.execute(_AGENTS, (owner,))
        for agent in agents:
            title = redact(_str(agent["name"]))[:150]
            template = _template(agent["template_name"], title)
            instructions = redact(_str(agent["system_prompt"]))
            text = f"Octopus · {title}\nMantle · {template}\n{instructions}"
            if len(text) > 20000 or len(text.encode()) > MAX_TOKEN:
                raise ImportErrorCode("archive_limit")
            _write(
                out,
                {
                    "type": "document",
                    "id": "agent-" + _key(agent["agent_id"]),
                    "title": title,
                    "at": agent["created_at"],
                    "text": text,
                },
            )
    with conn.cursor(name="mantle_devices") as devices:
        devices.itersize = 32
        devices.execute(_DEVICES, (owner,))
        for device in devices:
            title = redact(_str(device["name"]))[:150]
            platform = redact(_str(device["platform"]))[:80]
            _write(
                out,
                {
                    "type": "document",
                    "id": f"device-{device['id']}",
                    "title": title,
                    "at": device["created_at"],
                    "text": f"Octopus · {title} ({platform}) · Re-enroll this device in Mantle.",
                },
            )
    if out.tell() == manifest:
        raise ImportErrorCode("empty_archive")


def export_octopus(dsn: str, owner: int, output: Path) -> None:
    if not dsn or owner <= 0:
        raise ImportErrorCode("missing_owner")
    with psycopg.connect(
        dsn,
        row_factory=dict_row,
        connect_timeout=8,
        options="-c default_transaction_read_only=on -c search_path=pg_catalog",
    ) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '120s'")
        descriptor = os.open(
            output, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600
        )
        try:
            with os.fdopen(descriptor, "wb") as out:
                _export(conn, owner, out)
        except BaseException:
            output.unlink(missing_ok=True)
            raise
