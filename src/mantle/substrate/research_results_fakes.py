"""In-memory structured result store with the Postgres behaviour."""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .research_results_protocol import Result, ResultNotFound, check_result, describe


def _order(row: Result) -> tuple[datetime, UUID]:
    assert row.created_at is not None
    return row.created_at, row.id


class InMemoryResultStore:
    def __init__(self) -> None:
        self._rows: list[tuple[UUID, Result]] = []
        self.runs: set[tuple[UUID, UUID]] = set()

    async def add(self, ctx: TenantContext, results: list[Result], now: datetime) -> list[Result]:
        for result in results:
            check_result(result)
            if (ctx.user_id, result.run_id) not in self.runs:
                raise ResultNotFound
        saved = [replace(r, created_at=now) for r in results]
        self._rows += [(ctx.user_id, r) for r in saved]
        return saved

    async def for_runs(
        self, ctx: TenantContext, scope_id: str, run_ids: list[UUID], keys: list[str]
    ) -> list[Result]:
        matches = [
            r
            for owner, r in self._rows
            if owner == ctx.user_id
            and r.scope_id == scope_id
            and r.run_id in run_ids
            and r.key in keys
        ]
        return sorted(matches, key=_order)[:2000]

    async def catalog(self, ctx: TenantContext, scope_id: str) -> list[JsonObject]:
        groups: dict[tuple[str, str], list[Result]] = {}
        for owner, r in self._rows:
            if owner == ctx.user_id and r.scope_id == scope_id:
                groups.setdefault((r.key, r.kind), []).append(r)
        out: list[JsonObject] = []
        for (key, kind), rows in sorted(groups.items())[:2000]:
            last = max(rows, key=_order)
            shape = last.payload.get("axes") if kind == "array" else last.payload.get("columns")
            assert last.created_at is not None
            out.append(
                {
                    "key": key,
                    "kind": kind,
                    "count": len(rows),
                    "runs": len({r.run_id for r in rows}),
                    "last_at": dict(last.at),
                    "updated_at": last.created_at.isoformat(),
                    **describe(kind, shape),
                }
            )
        return out
