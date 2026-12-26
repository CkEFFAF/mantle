"""Sources a Bot quoted word for word, and the marks that stand for them in a text (0019 §4)."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork
from .research_refs_protocol import Ref, RefEntry, RefKind

MAX_QUOTE = 1000
MAX_MARKS = 100
MAX_COPIES = 256 * 1024 * 1024
"""Bytes of cited files kept for one owner. Beyond it only the quote is kept."""

FOOTNOTE = re.compile(r"\[\^([^\]\n]{1,200})\]")
"""Anything written like a footnote."""
_MARK = re.compile(r"(?:推论[:：]\s*)?s[1-9]\d{0,8}(?:\s*[,，]\s*s[1-9]\d{0,8})*")


def mark_numbers(inside: str) -> tuple[int, ...] | None:
    """The sources of ``[^s3]`` or ``[^推论:s3,s5]``. None when it is some other footnote."""
    text = inside.strip()
    if not _MARK.fullmatch(text):
        return None
    return tuple(int(n) for n in re.findall(r"\d+", text))


def marks_in(text: str) -> list[int]:
    found: dict[int, None] = {}
    for match in FOOTNOTE.finditer(text):
        found.update(dict.fromkeys(mark_numbers(match.group(1)) or ()))
    return list(found)


@dataclass(frozen=True, slots=True)
class Citation:
    """``ref`` names a research object (``F-01``, ``paper:id#paragraph``). A file has a path."""

    id: UUID
    scope_id: str
    bot_id: UUID | None
    quote: str = field(repr=False)
    checked_at: datetime
    ref: str = ""
    device_id: UUID | None = None
    device_name: str = ""
    path: str = ""
    line: int | None = None
    sha256: str | None = None
    number: int = 0
    kept: bool = False
    """Whether the server has the whole file as it was when it was cited."""


@dataclass(frozen=True, slots=True)
class Material:
    """What can be quoted from one research object."""

    entry: RefEntry
    parts: tuple[tuple[str, str], ...] = field(repr=False)
    """Texts with their anchors; only paragraphs of a paper have one."""
    values: Mapping[str, tuple[float, ...]] = field(default_factory=dict, repr=False)
    """Numbers by name. The first is the one to show: a metric's last value, then its extremes."""


class CitationStore(Protocol):
    async def material(
        self, ctx: TenantContext, scope: str, refs: Sequence[Ref]
    ) -> list[Material | None]:
        """In the order asked; None when this project has no such object."""
        ...

    async def listed(self, ctx: TenantContext, scope: str, kinds: Sequence[RefKind]) -> list[str]:
        """The refs of this project's newest entries of these kinds, at most ``MAX_FOUND``."""
        ...

    async def keep(
        self,
        ctx: TenantContext,
        draft: Citation,
        work: UnitOfWork | None = None,
        *,
        text: str | None = None,
    ) -> Citation:
        """Give it the project's next number. The same quote of the same source keeps its own.
        ``text`` is the whole file ``draft.sha256`` stands for."""
        ...

    async def copy(self, ctx: TenantContext, scope: str, number: int) -> tuple[Citation, str]:
        """The file as it was when it was cited; ``LookupError`` when there is no copy."""
        ...

    async def numbered(
        self,
        ctx: TenantContext,
        scope: str,
        numbers: Sequence[int],
        work: UnitOfWork | None = None,
    ) -> list[Citation]: ...
