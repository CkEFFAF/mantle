"""In-memory experiment-record store with the Postgres behaviour."""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .research_records_protocol import (
    ExpRecord,
    ExpRecordConflict,
    Subject,
    check_notes,
    check_spec,
)


class InMemoryExpRecordStore:
    def __init__(self) -> None:
        self._rows: dict[tuple[UUID, str, str, str], ExpRecord] = {}

    @staticmethod
    def _k(
        ctx: TenantContext, scope_id: str, subject: Subject, subject_id: UUID | None
    ) -> tuple[UUID, str, str, str]:
        return (
            ctx.user_id,
            scope_id,
            subject,
            "project" if subject == "project" else str(subject_id),
        )

    async def get(
        self, ctx: TenantContext, scope_id: str, subject: Subject, subject_id: UUID | None
    ) -> ExpRecord | None:
        return self._rows.get(self._k(ctx, scope_id, subject, subject_id))

    async def save(
        self, ctx: TenantContext, record: ExpRecord, now: datetime, *, expected: int | None = None
    ) -> ExpRecord:
        check_spec(record.spec)
        check_notes(record.notes)
        key = self._k(ctx, record.scope_id, record.subject, record.subject_id)
        old = self._rows.get(key)
        if expected is None and old is not None:
            raise ExpRecordConflict(old.version)
        if expected is not None and (old is None or old.version != expected):
            raise ExpRecordConflict(old.version if old else 0)
        saved = replace(record, version=(old.version + 1) if old else 1, updated_at=now)
        self._rows[key] = saved
        return saved

    async def many(
        self, ctx: TenantContext, scope_id: str, subject_ids: list[UUID]
    ) -> list[ExpRecord]:
        want = {str(i) for i in subject_ids}
        return [
            r
            for (o, s, subj, k), r in self._rows.items()
            if o == ctx.user_id and s == scope_id and subj != "project" and k in want
        ]
