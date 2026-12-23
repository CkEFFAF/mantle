"""What is known about a device, for every bot that may use it (0011 §3.1)."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

type NoteKind = Literal["software", "environment", "storage", "network", "issue", "other"]
NOTE_KINDS: tuple[NoteKind, ...] = (
    "software",
    "environment",
    "storage",
    "network",
    "issue",
    "other",
)
MAX_TITLE = 120
MAX_BODY = 4000
MAX_NOTES = 100
"""Per device."""


class NoteMissing(Exception):
    """No such note, or no such device of this owner."""


class NoteConflict(Exception):
    """The note changed meanwhile, or another one has this title."""


class NoteLocked(Exception):
    """The owner wrote or confirmed the note with this title; a bot cannot replace it."""


class TooManyNotes(Exception):
    pass


@dataclass(frozen=True, slots=True)
class DeviceNote:
    id: UUID
    device_id: UUID
    kind: NoteKind
    title: str
    body: str = field(repr=False)
    confirmed: bool
    """Written or confirmed by the owner. Anything else is a bot's observation: external text."""
    author_bot_id: UUID | None
    author_name: str | None
    version: int
    created_at: datetime
    checked_at: datetime

    def __post_init__(self) -> None:
        if (
            self.kind not in NOTE_KINDS
            or not 1 <= len(self.title) <= MAX_TITLE
            or not self.title.isprintable()
            or not 1 <= len(self.body) <= MAX_BODY
            or "\x00" in self.body
            or (self.author_name is not None and not 1 <= len(self.author_name) <= 100)
        ):
            raise ValueError("Invalid device note")


class DeviceNoteStore(Protocol):
    async def of_device(self, ctx: TenantContext, device_id: UUID) -> list[DeviceNote]:
        """The owner's own first, then the latest."""
        ...

    async def counts(self, ctx: TenantContext) -> Mapping[UUID, int]:
        """Notes for each device that has any."""
        ...

    async def confirmed(
        self, ctx: TenantContext, devices: Collection[UUID], *, limit: int = 12
    ) -> list[DeviceNote]:
        """The latest of the owner's own notes about these devices."""
        ...

    async def observe(self, ctx: TenantContext, note: DeviceNote) -> DeviceNote:
        """Save a bot's note, or replace a bot's note with the same title. Raises
        ``NoteMissing``, ``NoteLocked`` or ``TooManyNotes``."""
        ...

    async def add(self, ctx: TenantContext, note: DeviceNote) -> DeviceNote:
        """Save the owner's note. Raises ``NoteMissing``, ``NoteConflict`` or ``TooManyNotes``."""
        ...

    async def edit(self, ctx: TenantContext, note: DeviceNote) -> DeviceNote:
        """Replace version ``note.version`` with the owner's text, which confirms it. Raises
        ``NoteMissing`` or ``NoteConflict``."""
        ...

    async def remove(self, ctx: TenantContext, device_id: UUID, note_id: UUID) -> bool: ...
