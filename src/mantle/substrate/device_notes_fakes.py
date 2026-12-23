"""In-memory device notes."""

from collections import Counter
from collections.abc import Callable, Collection, Mapping
from dataclasses import replace
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .device_notes_protocol import (
    MAX_NOTES,
    DeviceNote,
    NoteConflict,
    NoteLocked,
    NoteMissing,
    TooManyNotes,
)


class InMemoryDeviceNoteStore:
    def __init__(self, owns: Callable[[TenantContext, UUID], bool]) -> None:
        self._owns = owns
        self.rows: dict[tuple[UUID, UUID], DeviceNote] = {}

    def _mine(self, ctx: TenantContext) -> list[DeviceNote]:
        rows = [note for (owner, _), note in self.rows.items() if owner == ctx.user_id]
        return sorted(rows, key=lambda n: (-n.checked_at.timestamp(), n.id))

    def _titled(self, ctx: TenantContext, note: DeviceNote) -> DeviceNote | None:
        wanted = (note.device_id, note.title.lower())
        return next((n for n in self._mine(ctx) if (n.device_id, n.title.lower()) == wanted), None)

    def _save(self, ctx: TenantContext, note: DeviceNote) -> DeviceNote:
        self.rows[ctx.user_id, note.id] = note
        return note

    def _insert(self, ctx: TenantContext, note: DeviceNote) -> DeviceNote:
        if sum(n.device_id == note.device_id for n in self._mine(ctx)) >= MAX_NOTES:
            raise TooManyNotes
        return self._save(ctx, replace(note, version=1))

    async def of_device(self, ctx: TenantContext, device_id: UUID) -> list[DeviceNote]:
        rows = [n for n in self._mine(ctx) if n.device_id == device_id]
        return sorted(rows, key=lambda n: not n.confirmed)

    async def counts(self, ctx: TenantContext) -> Mapping[UUID, int]:
        return dict(Counter(n.device_id for n in self._mine(ctx)))

    async def confirmed(
        self, ctx: TenantContext, devices: Collection[UUID], *, limit: int = 12
    ) -> list[DeviceNote]:
        return [n for n in self._mine(ctx) if n.confirmed and n.device_id in devices][:limit]

    async def observe(self, ctx: TenantContext, note: DeviceNote) -> DeviceNote:
        if note.confirmed:
            raise ValueError("A bot cannot confirm its own note")
        if not self._owns(ctx, note.device_id):
            raise NoteMissing
        had = self._titled(ctx, note)
        if had is None:
            return self._insert(ctx, note)
        if had.confirmed:
            raise NoteLocked
        return self._save(
            ctx, replace(note, id=had.id, version=had.version + 1, created_at=had.created_at)
        )

    async def add(self, ctx: TenantContext, note: DeviceNote) -> DeviceNote:
        if not self._owns(ctx, note.device_id):
            raise NoteMissing
        if self._titled(ctx, note):
            raise NoteConflict
        return self._insert(ctx, note)

    async def edit(self, ctx: TenantContext, note: DeviceNote) -> DeviceNote:
        had = self.rows.get((ctx.user_id, note.id))
        if had is None or had.device_id != note.device_id:
            raise NoteMissing
        same = self._titled(ctx, note)
        if had.version != note.version or (same is not None and same.id != note.id):
            raise NoteConflict
        return self._save(
            ctx,
            replace(
                had,
                kind=note.kind,
                title=note.title,
                body=note.body,
                confirmed=True,
                version=had.version + 1,
                checked_at=note.checked_at,
            ),
        )

    async def remove(self, ctx: TenantContext, device_id: UUID, note_id: UUID) -> bool:
        had = self.rows.get((ctx.user_id, note_id))
        if had is None or had.device_id != device_id:
            return False
        del self.rows[ctx.user_id, note_id]
        return True
