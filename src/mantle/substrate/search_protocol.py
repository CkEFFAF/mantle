"""A bounded, tenant-scoped lookup of private workspace names."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

type Source = Literal["file", "task", "bot", "user"]


@dataclass(frozen=True, slots=True)
class Match:
    id: UUID
    scope_id: str
    title: str
    snippet: str
    updated_at: datetime
    path: str | None = None


class Directory(Protocol):
    async def lookup(self, ctx: TenantContext, kind: Source, query: str, limit: int) -> list[Match]:
        """Return only the caller's live, visible results for one category."""


def simple_lower(text: str) -> str:
    # Treat each code point independently, as in the SQL translate mapping.
    if text.isascii():
        return text.lower()
    return "".join(char.lower() if char != "İ" else "i" for char in text)


def case_pairs(value: str) -> tuple[str, str]:
    """Supply non-ASCII case pairs on PostgreSQL builds without ICU."""
    pairs = {
        upper: char
        for char in value
        if not char.isascii()
        for upper in (char.upper(), char.title())
        if len(upper) == 1 and simple_lower(upper) == char and upper != char
    }
    # These capitals are not recovered by uppercasing the lowercase form.
    for source in "İϴẞΩKÅ":
        target = simple_lower(source)
        if target in value:
            pairs[source] = target
    return "".join(pairs), "".join(pairs.values())


def term(query: str) -> str:
    value = query.strip()
    if not value or len(value) > 500 or "\0" in value:
        raise ValueError("Invalid query")
    return simple_lower(value)
