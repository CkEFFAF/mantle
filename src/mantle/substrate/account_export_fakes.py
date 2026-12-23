"""In-memory account export reads."""

from collections.abc import AsyncIterator
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .account_export_protocol import ExportedFile, ExportSize


class InMemoryAccountExport:
    def __init__(self) -> None:
        self.owned: dict[tuple[UUID, str], list[str]] = {}
        self.library: dict[UUID, list[ExportedFile]] = {}

    async def size(self, ctx: TenantContext) -> ExportSize:
        files = await self.files(ctx)
        return ExportSize(len(files), sum(file.size for file in files))

    async def files(self, ctx: TenantContext) -> list[ExportedFile]:
        return self.library.get(ctx.user_id, [])

    async def rows(self, ctx: TenantContext, table: str) -> AsyncIterator[list[str]]:
        if page := self.owned.get((ctx.user_id, table)):
            yield page
