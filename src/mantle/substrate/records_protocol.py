"""Typed records, their history and links, and the query language over their bodies."""

import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Annotated, Literal, Protocol
from uuid import UUID

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints
from referencing import Registry
from referencing.exceptions import Unresolvable

from mantle.core import context
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel, content_trust, recorded_origin

from .events_protocol import EventActor, EventDraft
from .protocol import Owner, UnitOfWork

type Trust = TrustLevel
MAX_BODY_BYTES = 64 * 1024
MAX_TITLE = 200
PROJECT_TYPE = "project"
REL = re.compile(r"[a-z][a-z0-9_]{0,31}")
_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")


class RecordNotFound(LookupError):
    """The record does not exist or is not visible to the caller."""


class RecordForbidden(PermissionError):
    """The caller can see the record or scope but may not change it."""


class RecordConflict(ValueError):
    """The record changed since the caller read it."""

    def __init__(self, current: int) -> None:
        super().__init__("Record version conflict")
        self.current = current


class InvalidRecord(ValueError):
    """The body does not match its type, or a link or query is malformed."""


type Tag = Annotated[str, StringConstraints(min_length=1, max_length=64)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Project(_Body):
    title: Annotated[str, StringConstraints(min_length=1, max_length=MAX_TITLE)]
    status: Literal["active", "archived"]


class Note(_Body):
    text: Annotated[str, StringConstraints(min_length=1, max_length=20_000)]
    tags: list[Tag] = Field(default_factory=list, max_length=32)


class Todo(_Body):
    text: Annotated[str, StringConstraints(min_length=1, max_length=2_000)]
    done: bool = False
    due: datetime | None = None
    tags: list[Tag] = Field(default_factory=list, max_length=32)


class Bookmark(_Body):
    url: Annotated[str, StringConstraints(min_length=1, max_length=2_048, pattern=r"^https?://")]
    title: Annotated[str, StringConstraints(max_length=200)] | None = None
    note: Annotated[str, StringConstraints(max_length=5_000)] | None = None
    tags: list[Tag] = Field(default_factory=list, max_length=32)


class Decision(_Body):
    text: Annotated[str, StringConstraints(min_length=1, max_length=5_000)]
    rationale: Annotated[str, StringConstraints(max_length=20_000)] | None = None
    tags: list[Tag] = Field(default_factory=list, max_length=32)


class Item(BaseModel):
    """A free-form record for bots and tools; any JSON object with an optional title."""

    model_config = ConfigDict(extra="allow", hide_input_in_errors=True)

    title: Annotated[str, StringConstraints(max_length=200)] | None = None


def _first_line(text: str) -> str:
    return text.strip().splitlines()[0][:MAX_TITLE] if text.strip() else ""


@dataclass(frozen=True, slots=True)
class RecordType:
    name: str
    version: int
    model: type[BaseModel]
    title: Callable[[JsonObject], str]


RECORD_TYPES: Mapping[str, RecordType] = MappingProxyType(
    {
        PROJECT_TYPE: RecordType(PROJECT_TYPE, 1, Project, lambda b: str(b["title"])),
        "note": RecordType("note", 1, Note, lambda b: _first_line(str(b["text"]))),
        "todo": RecordType("todo", 1, Todo, lambda b: _first_line(str(b["text"]))),
        "bookmark": RecordType(
            "bookmark", 1, Bookmark, lambda b: str(b.get("title") or b["url"])[:MAX_TITLE]
        ),
        "decision": RecordType("decision", 1, Decision, lambda b: _first_line(str(b["text"]))),
        "item": RecordType("item", 1, Item, lambda b: str(b.get("title") or "Item")[:MAX_TITLE]),
    }
)
RECORD_SCHEMAS: Mapping[str, dict[str, JsonValue]] = MappingProxyType(
    {name: kind.model.model_json_schema() for name, kind in RECORD_TYPES.items()}
)


def validate_body(record_type: str, body: Mapping[str, JsonValue]) -> tuple[int, str, JsonObject]:
    """Return the schema version, derived title and normalized body of a record."""
    kind = RECORD_TYPES.get(record_type)
    if kind is None:
        raise InvalidRecord
    try:
        normalized: JsonObject = kind.model.model_validate(dict(body)).model_dump(
            mode="json", exclude_none=True
        )
        encoded = json.dumps(normalized, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        if len(encoded.encode("utf-8")) > MAX_BODY_BYTES or r"\u0000" in encoded.replace(
            "\\\\", ""
        ):
            raise InvalidRecord
    except (ValueError, RecursionError):
        raise InvalidRecord from None
    return kind.version, kind.title(normalized) or record_type, normalized


def validate_registered_body(schema: JsonObject, body: JsonObject) -> None:
    # An empty registry supports document-local references without fetching external resources.
    try:
        if not Draft202012Validator(schema, registry=Registry()).is_valid(body):
            raise InvalidRecord
    except (SchemaError, Unresolvable, RecursionError):
        raise InvalidRecord from None


def project_body(scope_id: str, title: str | None, status: str) -> JsonObject:
    return {"title": title or scope_id.rsplit(":", 1)[-1], "status": status}


type Operator = Literal["eq", "ne", "lt", "le", "gt", "ge", "in", "contains", "exists"]
_COMPARE = {"eq": "==", "ne": "!=", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}
type Scalar = str | int | float | bool | None


class Predicate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: list[Annotated[str, StringConstraints(pattern=rf"^{_KEY.pattern}$")]] = Field(
        min_length=1, max_length=6
    )
    op: Operator
    value: Scalar | list[Scalar] = None


def _literal(value: Scalar) -> str:
    if isinstance(value, bool) or value is None:
        return json.dumps(value)
    if isinstance(value, int | float):
        if isinstance(value, float) and not math.isfinite(value):
            raise InvalidRecord  # jsonpath has no literal for NaN or infinity
        return json.dumps(value)
    return json.dumps(value, ensure_ascii=True)


def jsonpath_filter(predicates: Sequence[Predicate]) -> str | None:
    """Compile predicates into one jsonpath predicate, passed to SQL as a parameter.

    Keys are restricted to identifiers and quoted; values are JSON literals. The result
    is data for ``body @@ $n::jsonpath``, never SQL text.
    """
    if not predicates:
        return None
    if len(predicates) > 16:
        raise InvalidRecord
    clauses = []
    for predicate in predicates:
        path = "$" + "".join(f'."{key}"' for key in predicate.path)
        value = predicate.value
        if predicate.op == "exists":
            clauses.append(f"exists({path})")
        elif predicate.op == "contains":
            if isinstance(value, list):
                raise InvalidRecord
            clauses.append(f"exists({path}[*] ? (@ == {_literal(value)}))")
        elif predicate.op == "in":
            if not isinstance(value, list) or not 1 <= len(value) <= 32:
                raise InvalidRecord
            clauses.append("(" + " || ".join(f"{path} == {_literal(item)}" for item in value) + ")")
        else:
            if isinstance(value, list):
                raise InvalidRecord
            clauses.append(f"{path} {_COMPARE[predicate.op]} {_literal(value)}")
    return " && ".join(clauses)


@dataclass(frozen=True, slots=True)
class Record:
    id: UUID
    owner: Owner
    scope_id: str
    type: str
    schema_version: int
    title: str
    body: JsonObject
    trust: Trust
    provenance: JsonObject
    version: int
    created_by: JsonObject
    updated_by: JsonObject
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class RecordDraft:
    id: UUID
    scope_id: str
    type: str
    body: JsonObject
    trust: Trust = "internal"
    provenance: JsonObject | None = None


@dataclass(frozen=True, slots=True)
class RecordVersion:
    version: int
    title: str
    body: JsonObject
    actor: JsonObject
    created_at: datetime
    trust: Trust = "untrusted"
    provenance: JsonObject = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RecordLink:
    src_id: UUID
    rel: str
    dst_id: UUID
    created_at: datetime


@dataclass(frozen=True, slots=True)
class RecordQuery:
    scope_id: str
    descendants: bool = False
    types: tuple[str, ...] = ()
    where: tuple[Predicate, ...] = ()
    before: tuple[datetime, UUID] | None = None
    limit: int = 50
    text: str | None = None


def actor_json(ctx: TenantContext) -> JsonObject:
    return {"kind": "user", "id": str(ctx.user_id)}


def record_event(ctx: TenantContext, record: Record, event_type: str, **fields: str) -> EventDraft:
    request_id = context.request_id.get()
    return EventDraft(
        record.owner,
        EventActor("user", ctx.user_id, "session"),
        event_type,
        {"user_id": str(ctx.user_id), "record_id": str(record.id), "type": record.type, **fields},
        scope_id=record.scope_id,
        request_id=UUID(request_id) if request_id else None,
        trust=content_trust(record.trust, record.provenance, reader=ctx.user_id),
        provenance=recorded_origin(record.provenance, f"record:{record.id}"),
    )


class RecordStore(Protocol):
    async def create(
        self,
        ctx: TenantContext,
        draft: RecordDraft,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Record:
        raise NotImplementedError

    async def get(
        self, ctx: TenantContext, record_id: UUID, *, work: UnitOfWork | None = None
    ) -> Record | None:
        raise NotImplementedError

    async def query(self, ctx: TenantContext, query: RecordQuery) -> list[Record]:
        raise NotImplementedError

    async def update(
        self,
        ctx: TenantContext,
        record_id: UUID,
        body: JsonObject,
        expected_version: int,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
        trust: Trust | None = None,
        provenance: JsonObject | None = None,
    ) -> Record:
        raise NotImplementedError

    async def delete(
        self, ctx: TenantContext, record_id: UUID, *, work: UnitOfWork | None = None
    ) -> None:
        raise NotImplementedError

    async def history(
        self, ctx: TenantContext, record_id: UUID, *, limit: int = 50
    ) -> list[RecordVersion]:
        raise NotImplementedError

    async def link(
        self,
        ctx: TenantContext,
        src_id: UUID,
        rel: str,
        dst_id: UUID,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> RecordLink:
        raise NotImplementedError

    async def unlink(
        self,
        ctx: TenantContext,
        src_id: UUID,
        rel: str,
        dst_id: UUID,
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        raise NotImplementedError

    async def links(self, ctx: TenantContext, record_id: UUID) -> list[RecordLink]:
        raise NotImplementedError

    async def search(self, ctx: TenantContext, text: str, *, limit: int = 20) -> list[Record]:
        """Every visible record matching ``text``, best match first."""
        raise NotImplementedError
