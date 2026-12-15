"""A fresh in-memory host per plugin installation and acting user. No network or disk I/O."""

import json
from collections.abc import Iterable
from copy import deepcopy
from dataclasses import dataclass
from urllib.parse import urlsplit

from pydantic import JsonValue, TypeAdapter

from .context import Body, Context

_body = TypeAdapter(Body)


@dataclass(frozen=True, slots=True)
class Call:
    method: str
    params: Body


class FakeHost:
    """Only test fixtures grant access. No plugin declaration is treated as approval."""

    def __init__(
        self,
        *,
        records: Iterable[str] = (),
        tools: Iterable[str] = (),
        events: Iterable[str] = (),
        network: Iterable[str] = (),
        storage_bytes: int = 10 * 1024 * 1024,
    ) -> None:
        if storage_bytes < 0:
            raise ValueError("Invalid storage limit")
        self._limit = storage_bytes
        self._grants = {}
        for category, values in (
            ("records", records),
            ("tools", tools),
            ("network", network),
            ("events", events),
        ):
            if isinstance(values, str):
                raise TypeError("Pass an iterable of names, not a string")
            self._grants[category] = frozenset(values)
        self._storage: Body = {}
        self._rows: dict[str, dict[str, Body]] = {}
        self.calls: list[Call] = []
        self.tool_results: Body = {}
        self.responses: dict[str, Body] = {}
        self.memories: list[Body] = []
        self.notifications: list[str] = []
        self.subscriptions: set[str] = set()
        self.context = Context(self)

    def _allow(self, group: str, name: str) -> None:
        if name not in self._grants[group]:
            raise PermissionError("Missing host grant")

    async def call(self, method: str, **params: JsonValue) -> JsonValue:
        def text(key: str) -> str:
            value = params.get(key)
            if not isinstance(value, str) or not value:
                raise ValueError("Expected a non-empty string")
            return value

        result: JsonValue = None
        if method in {"records.put", "records.get", "records.list"}:
            kind = text("kind")
            self._allow("records", kind)
            rows = self._rows.setdefault(kind, {})
            if method == "records.put":
                rows[text("key")] = deepcopy(_body.validate_python(params["body"], strict=True))
            elif method == "records.get":
                result = rows.get(text("key"))
            else:
                result = list(rows.values())
        elif method in {"storage.put", "storage.get", "storage.delete"}:
            key = text("key")
            if method == "storage.get":
                result = self._storage.get(key)
            elif method == "storage.delete":
                self._storage.pop(key, None)
            else:
                updated = {**self._storage, key: deepcopy(params["value"])}
                encoded = json.dumps(
                    updated, ensure_ascii=False, allow_nan=False, separators=(",", ":")
                )
                if len(encoded.encode("utf-8")) > self._limit:
                    raise ValueError("Storage quota reached")
                self._storage = updated
        elif method == "tools.invoke":
            name = text("name")
            self._allow("tools", name)
            result = self.tool_results[name]
        elif method == "events.subscribe":
            event = text("name")
            self._allow("events", event)
            self.subscriptions.add(event)
        elif method == "memory.recall":
            self._allow("tools", "memory.recall")
            result = [row for row in self.memories]
        elif method == "notify":
            self._allow("tools", "notify")
            self.notifications.append(text("text"))
        elif method == "http.fetch":
            url = text("url")
            target = urlsplit(url)
            if (
                not url.startswith("https://")
                or not url.isascii()
                or any(ord(c) <= 32 or ord(c) == 127 or c in "\\?#" for c in url)
                or not target.hostname
                or target.hostname != target.netloc
            ):
                raise PermissionError("Invalid HTTPS endpoint")
            self._allow("network", target.hostname)
            result = self.responses[url]
        else:
            raise PermissionError("Unknown host operation")
        self.calls.append(Call(method, deepcopy(params)))
        return deepcopy(result)
