"""In-memory codebase card store with the Postgres behaviour."""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .research_code_protocol import CodeCard, CodeCardConflict, CodeCardNotFound, check_card


class InMemoryCodeCardStore:
    def __init__(self) -> None:
        self._rows: dict[tuple[UUID, UUID], CodeCard] = {}
        self.repos: dict[tuple[UUID, UUID], str] = {}

    async def project(self, ctx: TenantContext, repo_id: UUID) -> str:
        try:
            return self.repos[(ctx.user_id, repo_id)]
        except KeyError:
            raise CodeCardNotFound from None

    async def get(self, ctx: TenantContext, repo_id: UUID) -> CodeCard:
        try:
            return self._rows[(ctx.user_id, repo_id)]
        except KeyError:
            raise CodeCardNotFound from None

    async def save(
        self, ctx: TenantContext, card: CodeCard, now: datetime, *, expected: int | None = None
    ) -> CodeCard:
        check_card(card)
        key = (ctx.user_id, card.repo_id)
        if key not in self.repos:
            raise CodeCardNotFound
        old = self._rows.get(key)
        if expected is None and old is not None:
            raise CodeCardConflict(old.version)
        if expected is not None and (old is None or old.version != expected):
            raise CodeCardConflict(old.version if old else 0)
        saved = replace(card, version=(old.version + 1) if old else 1, updated_at=now)
        self._rows[key] = saved
        return saved
