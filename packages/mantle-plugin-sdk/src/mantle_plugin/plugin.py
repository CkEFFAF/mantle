"""Instance-local registration for tools, event handlers and record types."""

import inspect
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol, get_args

from pydantic import BaseModel, JsonValue, TypeAdapter

from .context import Body, Context

type ActionClass = Literal[
    "read",
    "web.read",
    "record.write",
    "memory.write",
    "files.write",
    "device.exec",
    "device.admin",
    "job.launch",
    "job.move",
    "trigger.create",
    "agent.elevate",
    "external.send",
    "spend",
    "delete",
    "share.outside_project",
    "device.share",
]
type Handler = Callable[..., Awaitable[Any]]
_result = TypeAdapter(JsonValue)
_record_body = TypeAdapter(Body)
_NAME = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*")


@dataclass(frozen=True, slots=True)
class _Declaration:
    kind: Literal["tool", "record_schema", "on_event"]
    name: str
    version: int | None = None
    action_class: ActionClass | None = None


def _declare[T](item: T, declaration: _Declaration) -> T:
    name = declaration.name
    record = declaration.kind == "record_schema"
    if not _NAME.fullmatch(name) or len(name) > (64 if record else 100):
        raise ValueError("Invalid contribution name")
    if not record:
        if not inspect.iscoroutinefunction(item):
            raise TypeError("Tools and event handlers must be async")
        signature = inspect.signature(item)
        params = list(signature.parameters.values())
        positional = (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        if not params or params[0].kind not in positional:
            raise TypeError("The first argument must be the host context")
        if declaration.kind == "on_event":
            signature.bind(None, None)
        elif any(p.kind == inspect.Parameter.POSITIONAL_ONLY for p in params[1:]):
            raise TypeError("Tool arguments after the context must accept keywords")
    if "__mantle_declaration__" in vars(item):
        raise ValueError("Only one contribution per definition")
    setattr(item, "__mantle_declaration__", declaration)
    return item


class _RecordDecorator(Protocol):
    def __call__[M: BaseModel](self, model: type[M], /) -> type[M]: ...


class _HandlerDecorator(Protocol):
    def __call__[H: Handler](self, handler: H, /) -> H: ...


def record_schema(name: str, *, version: int) -> _RecordDecorator:
    if type(version) is not int or not 1 <= version <= 2**31 - 1:
        raise ValueError("Expected a positive schema version")

    def decorate[M: BaseModel](model: type[M]) -> type[M]:
        if not isinstance(model, type) or not issubclass(model, BaseModel):
            raise TypeError("Expected a Pydantic record model")
        return _declare(model, _Declaration("record_schema", name, version=version))

    return decorate


def tool(name: str, *, action_class: ActionClass) -> _HandlerDecorator:
    if action_class not in get_args(ActionClass.__value__):
        raise ValueError("Unknown action class")

    def decorate[H: Handler](handler: H) -> H:
        return _declare(handler, _Declaration("tool", name, action_class=action_class))

    return decorate


def on_event(name: str) -> _HandlerDecorator:
    def decorate[H: Handler](handler: H) -> H:
        return _declare(handler, _Declaration("on_event", name))

    return decorate


class Plugin:
    """No global registry. Pass the decorated objects this entry point exposes."""

    def __init__(self, *items: Handler | type[BaseModel]) -> None:
        self._tools: dict[str, Handler] = {}
        self._events: dict[str, Handler] = {}
        self._schemas: dict[str, type[BaseModel]] = {}
        declarations: list[_Declaration] = []
        seen: set[tuple[str, str]] = set()
        for item in items:
            d = vars(item).get("__mantle_declaration__")
            if not isinstance(d, _Declaration):
                raise TypeError("Expected a decorated contribution")
            if (d.kind, d.name) in seen:
                raise ValueError("Duplicate contribution")
            seen.add((d.kind, d.name))
            if isinstance(item, type):
                self._schemas[d.name] = item
            elif d.kind == "tool":
                self._tools[d.name] = item
            else:
                self._events[d.name] = item
            declarations.append(d)
        self.declarations = tuple(declarations)

    def validate_record(self, kind: str, body: Body) -> Body:
        value = self._schemas[kind].model_validate(body, strict=True).model_dump(mode="json")
        return _record_body.validate_python(value, strict=True)

    async def invoke(self, name: str, ctx: Context, arguments: Body) -> JsonValue:
        handler = self._tools[name]
        return _result.validate_python(await handler(ctx, **arguments), strict=True)

    async def dispatch(self, name: str, ctx: Context, event: Body) -> None:
        handler = self._events[name]
        await ctx.events.subscribe(name)
        await handler(ctx, event)
