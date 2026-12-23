"""Daily collections: the user's own tables with typed fields and private values (m34 §2.2, D-03).

Private field values never sit in ``values``: the store seals them with the instance data key and
returns only which private keys are filled. ``reveal`` opens them and writes an audit event;
``rows_for_bots`` never reads the sealed column. Rows of other accounts raise
``CollectionNotFound``.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

type FieldType = Literal[
    "text",
    "longtext",
    "date",
    "datetime",
    "number",
    "money",
    "select",
    "multiselect",
    "url",
    "bool",
]
type ReaderMode = Literal["all_bots", "bots", "none"]
type RowSourceKind = Literal["user", "capture", "routine", "import"]

FIELD_TYPES: tuple[FieldType, ...] = (
    "text",
    "longtext",
    "date",
    "datetime",
    "number",
    "money",
    "select",
    "multiselect",
    "url",
    "bool",
)
MAX_FIELDS = 40
MAX_ROWS = 10_000
MAX_VALUES_BYTES = 16_384
MAX_SECRET_BYTES = 8_192
KEY = re.compile(r"[a-z][a-z0-9_]{0,39}")


class CollectionNotFound(LookupError):
    """The collection or row does not exist, is archived, or belongs to someone else."""


class CollectionConflict(ValueError):
    def __init__(self, current: int) -> None:
        super().__init__("The item changed since it was read")
        self.current = current


class InvalidCollection(ValueError):
    """A value is out of range; the message names the field."""


class SecretsUnavailable(RuntimeError):
    """The instance data key is missing, or a sealed value no longer opens."""


@dataclass(frozen=True, slots=True)
class Field:
    key: str
    label: str
    type: FieldType = "text"
    options: JsonObject = field(default_factory=dict)
    """``select`` / ``multiselect``: ``{"choices": [...]}``; ``money``: ``{"currency": "CNY"}``."""
    private: bool = False
    expiry: bool = False
    required: bool = False


@dataclass(frozen=True, slots=True)
class Readers:
    mode: ReaderMode = "none"
    bot_ids: tuple[UUID, ...] = ()

    def allows(self, bot_id: UUID) -> bool:
        return self.mode == "all_bots" or (self.mode == "bots" and bot_id in self.bot_ids)


@dataclass(frozen=True, slots=True)
class Collection:
    id: UUID
    key: str
    name: str
    icon: str = "table"
    description: str = ""
    template_key: str | None = None
    readers: Readers = field(default_factory=Readers)
    fields: tuple[Field, ...] = ()
    archived: bool = False
    version: int = 1
    row_count: int = 0
    created_at: datetime | None = None

    def field(self, key: str) -> Field | None:
        return next((f for f in self.fields if f.key == key), None)


@dataclass(frozen=True, slots=True)
class RowSource:
    kind: RowSourceKind = "user"
    ref: str | None = None
    label: str | None = None


@dataclass(frozen=True, slots=True)
class Row:
    id: UUID
    collection_id: UUID
    values: JsonObject
    secret_keys: tuple[str, ...] = ()
    """Private fields that hold a value; the values themselves come only from ``reveal``."""
    source: RowSource = field(default_factory=RowSource)
    confirmed: bool = True
    version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class RowVersion:
    version: int
    values: JsonObject
    secret_keys: tuple[str, ...]
    actor: str
    created_at: datetime


def check_collection(collection: Collection) -> None:
    if KEY.fullmatch(collection.key) is None:
        raise InvalidCollection("key")
    if not collection.name.strip() or len(collection.name) > 40:
        raise InvalidCollection("name")
    if len(collection.icon) > 24 or len(collection.description) > 300:
        raise InvalidCollection("description")
    if (
        collection.readers.mode not in ("all_bots", "bots", "none")
        or len(collection.readers.bot_ids) > 50
    ):
        raise InvalidCollection("readers")
    check_fields(collection.fields)


def check_fields(fields: tuple[Field, ...]) -> None:
    if len(fields) > MAX_FIELDS:
        raise InvalidCollection("fields")
    seen: set[str] = set()
    for item in fields:
        if KEY.fullmatch(item.key) is None or item.key in seen:
            raise InvalidCollection("fields")
        seen.add(item.key)
        if not item.label.strip() or len(item.label) > 40 or item.type not in FIELD_TYPES:
            raise InvalidCollection("fields")
        if item.expiry and item.type not in ("date", "datetime"):
            raise InvalidCollection("fields")
        if item.type in ("select", "multiselect"):
            choices = item.options.get("choices")
            if (
                not isinstance(choices, list)
                or not 1 <= len(choices) <= 50
                or any(not isinstance(c, str) or not c or len(c) > 40 for c in choices)
            ):
                raise InvalidCollection("fields")


def split(
    fields: tuple[Field, ...], plain: JsonObject, secret: dict[str, JsonValue]
) -> tuple[JsonObject, dict[str, JsonValue]]:
    """Re-file every value under the current field list; unknown keys are dropped."""
    merged = {**plain, **secret}
    public = {f.key: merged[f.key] for f in fields if not f.private and f.key in merged}
    private = {f.key: merged[f.key] for f in fields if f.private and f.key in merged}
    return public, private


class CollectionStore(Protocol):
    async def collections(self, ctx: TenantContext, *, archived: bool = False) -> list[Collection]:
        """Collections with their fields and row counts, oldest first."""
        ...

    async def get_collection(self, ctx: TenantContext, collection_id: UUID) -> Collection: ...

    async def create_collection(
        self, ctx: TenantContext, collection: Collection, now: datetime
    ) -> Collection:
        """A duplicate ``key`` raises ``CollectionConflict``."""
        ...

    async def update_collection(
        self, ctx: TenantContext, collection: Collection, now: datetime, *, expected: int
    ) -> Collection:
        """Replace name, icon, description, readers and the archived flag (not fields)."""
        ...

    async def set_fields(
        self,
        ctx: TenantContext,
        collection_id: UUID,
        fields: tuple[Field, ...],
        now: datetime,
        *,
        expected: int,
    ) -> Collection:
        """Replace the field list; values of removed fields are dropped from every row, and values
        move between the plain and sealed parts when a field becomes private or public."""
        ...

    async def rows(
        self,
        ctx: TenantContext,
        collection_id: UUID,
        *,
        text: str | None = None,
        limit: int = 200,
    ) -> list[Row]:
        """Newest first; ``text`` matches non-private values only."""
        ...

    async def get_row(self, ctx: TenantContext, row_id: UUID) -> Row: ...

    async def save_row(
        self,
        ctx: TenantContext,
        row: Row,
        secrets: dict[str, JsonValue | None],
        now: datetime,
        *,
        expected: int | None = None,
        actor: str = "user",
    ) -> Row:
        """Create (``expected`` None) or replace ``values``; ``secrets`` updates private values
        (``None`` clears one, absent keys are kept). Each write keeps a version."""
        ...

    async def delete_row(self, ctx: TenantContext, row_id: UUID) -> None: ...

    async def reveal(
        self, ctx: TenantContext, row_id: UUID, request_id: UUID | None = None
    ) -> dict[str, JsonValue]:
        """Open the private values and record ``daily.secret.revealed`` (row id and keys only)."""
        ...

    async def history(self, ctx: TenantContext, row_id: UUID) -> list[RowVersion]: ...

    async def rows_for_bots(
        self, ctx: TenantContext, collection_id: UUID, *, text: str | None = None, limit: int = 50
    ) -> list[Row]:
        """Confirmed rows without anything private: the only read a bot or generator gets."""
        ...
