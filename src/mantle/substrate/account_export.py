"""PostgreSQL reads behind an account export."""

from collections.abc import AsyncIterator
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .account_export_protocol import ExportedFile, ExportSize, folder_path, safe_name
from .database import Database
from .registry import tenant_query

_PAGE = 500


class PostgresAccountExport:
    def __init__(self, database: Database) -> None:
        self._database = database

    @tenant_query
    async def size(self, ctx: TenantContext) -> ExportSize:
        async with self._database.tenant_transaction(ctx) as connection:
            row = await connection.fetchrow(
                """
                SELECT count(*) AS files, coalesce(sum(b.size), 0)::bigint AS bytes
                FROM public.library_items AS i
                JOIN public.file_versions AS v ON v.owner_kind = i.owner_kind
                  AND v.owner_id = i.owner_id AND v.item_id = i.id AND v.id = i.current_version_id
                JOIN public.blobs AS b ON b.owner_kind = v.owner_kind
                  AND b.owner_id = v.owner_id AND b.sha256 = v.blob_sha256
                WHERE i.owner_kind = 'user' AND i.owner_id = $1 AND i.deleted_at IS NULL
                """,
                ctx.user_id,
            )
        assert row is not None
        return ExportSize(row["files"], row["bytes"])

    @tenant_query
    async def files(self, ctx: TenantContext) -> list[ExportedFile]:
        async with self._database.tenant_transaction(ctx) as connection:
            rows = await connection.fetch(
                """
                SELECT i.id, i.parent_id, i.name, b.sha256, b.size
                FROM public.library_items AS i
                LEFT JOIN public.file_versions AS v ON v.owner_kind = i.owner_kind
                  AND v.owner_id = i.owner_id AND v.item_id = i.id AND v.id = i.current_version_id
                LEFT JOIN public.blobs AS b ON b.owner_kind = v.owner_kind
                  AND b.owner_id = v.owner_id AND b.sha256 = v.blob_sha256
                WHERE i.owner_kind = 'user' AND i.owner_id = $1 AND i.deleted_at IS NULL
                ORDER BY i.id
                """,
                ctx.user_id,
            )
        names: dict[UUID, tuple[UUID | None, str]] = {
            row["id"]: (row["parent_id"], row["name"]) for row in rows
        }
        return [
            ExportedFile(
                f"{folder_path(names, row['parent_id'])}/{safe_name(row['name'])}".lstrip("/"),
                row["sha256"],
                row["size"],
            )
            for row in rows
            if row["sha256"] is not None
        ]

    @tenant_query
    async def rows(self, ctx: TenantContext, table: str) -> AsyncIterator[list[str]]:
        async with self._database.tenant_transaction(ctx) as connection:
            await connection.execute("SET LOCAL statement_timeout = '120s'")
            cursor = await connection.cursor(
                "SELECT r::text AS row FROM public.mantle_export_rows($1) AS r", table, timeout=120
            )
            while page := await cursor.fetch(_PAGE, timeout=120):
                yield [record["row"] for record in page]
