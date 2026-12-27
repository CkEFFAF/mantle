"""In-memory experiment records bound to the supplied active projects and archive."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .research_protocol import ResearchNotFound, ResearchStore
from .research_records_protocol import (
    ExpRecord,
    ExpRecordConflict,
    ExpRecordNotFound,
    Scoring,
    Subject,
    check_notes,
    check_scoring,
    check_spec,
    subject_key,
)


class InMemoryExpRecordStore:
    def __init__(self, archive: ResearchStore, projects: set[str]) -> None:
        self._archive = archive
        self._projects = projects
        self._rows: dict[tuple[UUID, str, str, str], ExpRecord] = {}
        self._scoring: dict[UUID, Scoring] = {}
        self.logged: dict[UUID, list[str]] = {}
        """Metric names by owner: the experiments themselves live in another store."""

    async def _key(
        self, ctx: TenantContext, scope_id: str, subject: Subject, subject_id: UUID | None
    ) -> tuple[UUID, str, str, str]:
        key = subject_key(ctx, scope_id, subject, subject_id)
        if scope_id not in self._projects:
            raise ExpRecordNotFound
        if subject_id is not None:
            try:
                idea_id = subject_id
                if subject == "variant":
                    variant = await self._archive.get_variant(ctx, subject_id)
                    idea_id = variant.idea_id
                idea = await self._archive.get_idea(ctx, idea_id)
            except ResearchNotFound:
                raise ExpRecordNotFound from None
            if idea.scope_id != scope_id:
                raise ExpRecordNotFound
        return ctx.user_id, scope_id, subject, key

    async def get(
        self, ctx: TenantContext, scope_id: str, subject: Subject, subject_id: UUID | None
    ) -> ExpRecord | None:
        key = await self._key(ctx, scope_id, subject, subject_id)
        return deepcopy(self._rows.get(key))

    async def save(
        self, ctx: TenantContext, record: ExpRecord, now: datetime, *, expected: int | None = None
    ) -> ExpRecord:
        key = await self._key(ctx, record.scope_id, record.subject, record.subject_id)
        check_spec(record.spec)
        check_notes(record.notes)
        old = self._rows.get(key)
        if expected is None and old is not None:
            raise ExpRecordConflict(old.version)
        if expected is not None and (old is None or old.version != expected):
            raise ExpRecordConflict(old.version if old else 0)
        saved = replace(record, version=(old.version + 1) if old else 1, updated_at=now)
        self._rows[key] = deepcopy(saved)
        return saved

    async def many(
        self, ctx: TenantContext, scope_id: str, subject_ids: list[UUID]
    ) -> list[ExpRecord]:
        if scope_id not in self._projects:
            return []
        want = {str(i) for i in subject_ids}
        rows = [
            r
            for (o, s, subj, k), r in self._rows.items()
            if o == ctx.user_id and s == scope_id and subj != "project" and k in want
        ]
        return deepcopy(sorted(rows, key=lambda row: (row.subject, str(row.subject_id)))[:1000])

    async def scoring(self, ctx: TenantContext) -> Scoring | None:
        return deepcopy(self._scoring.get(ctx.user_id))

    async def metric_names(self, ctx: TenantContext) -> list[str]:
        return sorted(set(self.logged.get(ctx.user_id, [])))[:1000]

    async def save_scoring(
        self, ctx: TenantContext, score: JsonObject, now: datetime, *, expected: int | None = None
    ) -> Scoring:
        check_scoring(score)
        old = self._scoring.get(ctx.user_id)
        if (old.version if old else None) != expected:
            raise ExpRecordConflict(old.version if old else 0)
        saved = Scoring(deepcopy(score), (old.version if old else 0) + 1)
        self._scoring[ctx.user_id] = saved
        return deepcopy(saved)
