"""One way to point at any research object, and what it is connected to (0019 §3)."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

type RefKind = Literal[
    "idea",
    "variant",
    "finding",
    "claim",
    "doc",
    "baseline",
    "snapshot",
    "board",
    "report",
    "run",
    "paper",
]
REF_KINDS: tuple[RefKind, ...] = (
    "idea",
    "variant",
    "finding",
    "claim",
    "doc",
    "baseline",
    "snapshot",
    "board",
    "report",
    "run",
    "paper",
)
MAX_REFS = 100
MAX_FOUND = 30
MAX_RELATIONS = 200

MENTION = re.compile(r"\[\[([^\[\]\n]{1,160})\]\]")
_CODE = re.compile(r"([FCBDMTG])-\d{1,10}")
_CODE_KIND: dict[str, RefKind] = {
    "F": "finding",
    "C": "claim",
    "B": "baseline",
    "D": "doc",
    "M": "doc",
    "T": "snapshot",
    "G": "snapshot",
}
_TYPED = re.compile(
    r"(board|report|run|paper):([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"
    r"(?:#([a-z][a-z0-9.-]{0,79}))?"
)
_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,47}(?:/[a-z0-9][a-z0-9.-]{0,47})?")


@dataclass(frozen=True, slots=True)
class Ref:
    """What stands between ``[[`` and ``]]``: a code, ``idea/variant``, or ``kind:uuid#part``."""

    raw: str
    kind: RefKind
    id: UUID | None = None
    anchor: str = ""
    """A paragraph, figure or formula of a paper."""


def parse_ref(raw: str) -> Ref | None:
    text = raw.strip()
    if code := _CODE.fullmatch(text):
        return Ref(text, _CODE_KIND[code.group(1)])
    if typed := _TYPED.fullmatch(text):
        name, key, anchor = typed.groups()
        kind = next(kind for kind in REF_KINDS if kind == name)
        if anchor and kind != "paper":
            return None
        return Ref(text, kind, UUID(key), anchor or "")
    if _SLUG.fullmatch(text):
        return Ref(text, "variant" if "/" in text else "idea")
    return None


def refs_in(text: str) -> list[Ref]:
    found: dict[str, Ref] = {}
    for match in MENTION.finditer(text):
        ref = parse_ref(match.group(1))
        if ref is not None:
            found.setdefault(ref.raw, ref)
    return list(found.values())[:MAX_REFS]


@dataclass(frozen=True, slots=True)
class RefEntry:
    kind: RefKind
    id: UUID
    ref: str
    """What to write between the brackets."""
    title: str
    status: str = ""
    summary: str = ""
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Relation:
    entry: RefEntry
    rel: str
    anchor: str = ""


@dataclass(frozen=True, slots=True)
class Excerpt:
    text: str
    page: int | None = None
    kind: str = "para"
    label: str = ""


@dataclass(frozen=True, slots=True)
class Resolved:
    raw: str
    entry: RefEntry | None
    excerpt: Excerpt | None = None


@dataclass(frozen=True, slots=True)
class RefCard:
    entry: RefEntry
    body: str = ""
    """Markdown."""
    facts: JsonObject = field(default_factory=dict)
    out: tuple[Relation, ...] = ()
    into: tuple[Relation, ...] = ()


class ResearchRefs(Protocol):
    """The owner's own view of one project. Papers of no project belong to every project."""

    async def search(
        self, ctx: TenantContext, scope: str, query: str, kinds: Sequence[RefKind] = ()
    ) -> list[RefEntry]: ...

    async def resolve(
        self, ctx: TenantContext, scope: str, refs: Sequence[Ref]
    ) -> list[Resolved]: ...

    async def card(self, ctx: TenantContext, scope: str, kind: RefKind, key: UUID) -> RefCard:
        """``ResearchNotFound`` when it is not in this project."""
        ...
