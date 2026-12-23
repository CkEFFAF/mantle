"""Collections service: templates, value checks by field type, and the private/public split
(m34 §4.2; 0010 §3)."""

import re
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.collections_protocol import (
    KEY,
    Collection,
    CollectionConflict,
    CollectionStore,
    Field,
    InvalidCollection,
    Readers,
    Row,
    RowSource,
)

from .templates import BY_KEY, ICONS

_URL = re.compile(r"https?://[^\s]{1,1990}")
_CURRENCY = re.compile(r"[A-Z]{3}")


def check_value(item: Field, value: JsonValue) -> JsonValue:
    """One value in its stored form; raises ``InvalidCollection`` naming the field key."""
    bad = InvalidCollection(item.key)
    kind = item.type
    if kind in ("text", "longtext"):
        if not isinstance(value, str) or len(value) > (500 if kind == "text" else 4000):
            raise bad
        return value.strip()
    if kind == "date":
        if not isinstance(value, str):
            raise bad
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            raise bad from None
    if kind == "datetime":
        if not isinstance(value, str):
            raise bad
        try:
            return datetime.fromisoformat(value).isoformat()
        except ValueError:
            raise bad from None
    if kind == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise bad
        return value
    if kind == "money":
        currency = str(item.options.get("currency") or "CNY")
        amount: JsonValue = value
        if isinstance(value, dict):
            amount = value.get("amount")
            currency = str(value.get("currency") or currency)
        if isinstance(amount, bool) or not isinstance(amount, (str, int, float)):
            raise bad
        try:
            parsed = Decimal(str(amount))
        except InvalidOperation:
            raise bad from None
        if (
            not parsed.is_finite()
            or abs(parsed) >= Decimal("1e12")
            or not _CURRENCY.fullmatch(currency)
        ):
            raise bad
        return {"amount": str(parsed.quantize(Decimal("0.01"))), "currency": currency}
    if kind == "select":
        choices = item.options.get("choices") or []
        if not isinstance(value, str) or value not in choices:  # type: ignore[operator]
            raise bad
        return value
    if kind == "multiselect":
        choices = item.options.get("choices") or []
        if not isinstance(value, list) or any(v not in choices for v in value):  # type: ignore[operator]
            raise bad
        return list(dict.fromkeys(value))
    if kind == "url":
        if not isinstance(value, str) or _URL.fullmatch(value.strip()) is None:
            raise bad
        return value.strip()
    if not isinstance(value, bool):
        raise bad
    return value


def split_values(
    collection: Collection, values: JsonObject, *, creating: bool
) -> tuple[JsonObject, dict[str, JsonValue | None]]:
    """Plain values (the whole public part) and the private updates (``None`` clears)."""
    public: JsonObject = {}
    secrets: dict[str, JsonValue | None] = {}
    for key, value in values.items():
        item = collection.field(key)
        if item is None:
            raise InvalidCollection(key)
        empty = value is None or value == "" or value == []
        if item.private:
            secrets[key] = None if empty else check_value(item, value)
        elif not empty:
            public[key] = check_value(item, value)
    if creating:
        for item in collection.fields:
            if item.required and item.key not in public and secrets.get(item.key) is None:
                raise InvalidCollection(item.key)
    return public, secrets


class Vault:
    def __init__(
        self, store: CollectionStore, ids: Callable[[], UUID], now: Callable[[], datetime]
    ) -> None:
        self.store, self._ids, self._now = store, ids, now

    def now(self) -> datetime:
        return self._now()

    def new_id(self) -> UUID:
        return self._ids()

    async def _free_key(self, ctx: TenantContext, base: str) -> str:
        taken = {c.key for c in await self.store.collections(ctx, archived=True)}
        if base not in taken:
            return base
        for n in range(2, 100):
            candidate = f"{base[:36]}_{n}"
            if candidate not in taken:
                return candidate
        raise InvalidCollection("key")

    async def from_template(self, ctx: TenantContext, template_key: str) -> Collection:
        template = BY_KEY.get(template_key)
        if template is None:
            raise InvalidCollection("template_key")
        collection = Collection(
            self._ids(),
            await self._free_key(ctx, template.key),
            template.name,
            template.icon,
            template.description,
            template.key,
            Readers("none"),
            template.fields,
        )
        return await self._create(ctx, collection)

    async def create(
        self,
        ctx: TenantContext,
        name: str,
        fields: tuple[Field, ...],
        *,
        icon: str = "table",
        description: str = "",
        key: str | None = None,
    ) -> Collection:
        if icon not in ICONS:
            raise InvalidCollection("icon")
        wanted = key or f"c_{self._ids().hex[-8:]}"
        if KEY.fullmatch(wanted) is None:
            raise InvalidCollection("key")
        collection = Collection(
            self._ids(),
            await self._free_key(ctx, wanted),
            name,
            icon,
            description,
            None,
            Readers("none"),
            fields,
        )
        return await self._create(ctx, collection)

    async def _create(self, ctx: TenantContext, collection: Collection) -> Collection:
        try:
            return await self.store.create_collection(ctx, collection, self._now())
        except CollectionConflict:
            # Lost a race for the key: take the next free one once.
            retry = replace(collection, key=await self._free_key(ctx, collection.key))
            return await self.store.create_collection(ctx, retry, self._now())

    async def add_row(
        self,
        ctx: TenantContext,
        collection_id: UUID,
        values: JsonObject,
        *,
        source: RowSource | None = None,
        confirmed: bool = True,
        actor: str = "user",
    ) -> Row:
        collection = await self.store.get_collection(ctx, collection_id)
        public, secrets = split_values(collection, values, creating=True)
        if actor == "capture" and secrets:
            raise InvalidCollection("private")
        row = Row(
            self._ids(), collection.id, public, source=source or RowSource(), confirmed=confirmed
        )
        clean = {k: v for k, v in secrets.items() if v is not None}
        return await self.store.save_row(ctx, row, dict(clean), self._now(), actor=actor)

    async def update_row(
        self, ctx: TenantContext, row_id: UUID, values: JsonObject, expected: int
    ) -> Row:
        """``values`` replaces the plain part; private keys present are set or (null) cleared."""
        current = await self.store.get_row(ctx, row_id)
        collection = await self.store.get_collection(ctx, current.collection_id)
        public, secrets = split_values(collection, values, creating=False)
        return await self.store.save_row(
            ctx, replace(current, values=public), secrets, self._now(), expected=expected
        )

    async def confirm(self, ctx: TenantContext, row_id: UUID, expected: int) -> Row:
        current = await self.store.get_row(ctx, row_id)
        return await self.store.save_row(
            ctx, replace(current, confirmed=True), {}, self._now(), expected=expected
        )
