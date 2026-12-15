"""Typed asynchronous calls. The host, never the caller, chooses the acting principal."""

from dataclasses import dataclass
from typing import Protocol

from pydantic import JsonValue, TypeAdapter

type Body = dict[str, JsonValue]
_body = TypeAdapter(Body)
_results = TypeAdapter(list[Body])


class Host(Protocol):
    async def call(self, method: str, **params: JsonValue) -> JsonValue: ...


@dataclass(frozen=True, slots=True)
class _Client:
    _host: Host


class Records(_Client):
    async def get(self, kind: str, key: str) -> Body | None:
        value = await self._host.call("records.get", kind=kind, key=key)
        return None if value is None else _body.validate_python(value, strict=True)

    async def put(self, kind: str, key: str, body: Body) -> None:
        await self._host.call("records.put", kind=kind, key=key, body=body)

    async def list(self, kind: str) -> list[Body]:
        value = await self._host.call("records.list", kind=kind)
        return _results.validate_python(value, strict=True)


class Storage(_Client):
    async def get(self, key: str) -> JsonValue:
        return await self._host.call("storage.get", key=key)

    async def put(self, key: str, value: JsonValue) -> None:
        await self._host.call("storage.put", key=key, value=value)

    async def delete(self, key: str) -> None:
        await self._host.call("storage.delete", key=key)


class Tools(_Client):
    async def invoke(self, name: str, arguments: Body) -> JsonValue:
        return await self._host.call("tools.invoke", name=name, arguments=arguments)


class Events(_Client):
    async def subscribe(self, name: str) -> None:
        await self._host.call("events.subscribe", name=name)


class Memory(_Client):
    async def recall(self, query: str) -> list[Body]:
        value = await self._host.call("memory.recall", query=query)
        return _results.validate_python(value, strict=True)


class Http(_Client):
    async def fetch(self, url: str) -> Body:
        value = await self._host.call("http.fetch", url=url)
        return _body.validate_python(value, strict=True)


class Context:
    """Scoped to one invocation. The transport must enforce every permission."""

    def __init__(self, host: Host) -> None:
        self._host = host
        self.records = Records(host)
        self.storage = Storage(host)
        self.tools = Tools(host)
        self.events = Events(host)
        self.memory = Memory(host)
        self.http = Http(host)

    async def notify(self, text: str) -> None:
        await self._host.call("notify", text=text)
