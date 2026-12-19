"""A metadata-only view of personal memory events and recent run evidence."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal
from uuid import UUID

from pydantic import TypeAdapter

from mantle.core.tenancy import TenantContext

from .database import Database
from .events_protocol import ActorKind, ActorVia
from .registry import tenant_query

type AuditCursor = tuple[datetime, str]
type AuditSource = Literal["event", "run_trace"]
type AuditFilter = Literal["all", "write", "sens", "shared", "denied"]
type AuditAction = Literal[
    "created",
    "updated",
    "written",
    "retracted",
    "feedback",
    "read",
    "recalled",
    "used",
    "access",
    "protected_created",
    "protected_forgotten",
]
type AuditOutcome = Literal[
    "recorded", "allowed", "denied", "approval_required", "approved", "rejected"
]
type SensitiveCategory = Literal[
    "health", "financial", "identity", "location", "third_party", "other"
]

TRACE_RETENTION_DAYS: Final = 30
_SUMMARY_WINDOW = timedelta(days=7)

_PAGE = """
    WITH event_rows AS (
      SELECT 'event:' || e.id AS id, e.ts AS occurred_at, e.actor->>'kind' AS actor_kind,
        (e.actor->>'id')::uuid AS actor_id, e.actor->>'via' AS actor_via,
        CASE e.type
          WHEN 'memory.access_checked' THEN 'access'
          WHEN 'memory.read' THEN 'read'
          WHEN 'access.denied' THEN 'access'
          ELSE split_part(e.type, '.', 2)
        END AS action,
        CASE e.type
          WHEN 'memory.access_checked' THEN e.payload->>'outcome'
          WHEN 'memory.read' THEN e.payload->>'outcome'
          WHEN 'access.denied' THEN
            CASE e.payload->>'reason' WHEN 'approval_required' THEN 'approval_required' ELSE 'denied' END
          ELSE 'recorded'
        END AS outcome,
        (e.payload->>'memory_id')::uuid AS memory_id,
        COALESCE(e.scope_id, CASE
          WHEN split_part(e.payload->>'shared_scope_id', '/', 1) = ANY($8::text[])
          THEN e.payload->>'shared_scope_id'
        END) AS scope_id, (e.payload->>'run_id')::uuid AS run_id,
        e.payload->>'category' AS category, (e.payload->>'approval_id')::uuid AS approval_id,
        (e.payload->>'count')::integer AS count, e.payload->>'reason' AS reason, 'event' AS source,
        (e.type IN ('memory.protected_created', 'memory.protected_forgotten')
          OR COALESCE((e.payload->>'protected')::boolean, false)) AS protected
      FROM public.events e
      WHERE e.ts > $2 AND e.ts <= $3
        AND ((e.owner_kind = 'user' AND e.owner_id = $1)
          OR (e.owner_kind = 'group' AND e.owner_id = ANY($9::uuid[])
              AND e.actor->>'id' = $1::uuid::text AND e.actor->>'kind' = 'user'))
        AND (e.type IN ('memory.created', 'memory.updated', 'memory.written', 'memory.retracted',
                        'memory.feedback', 'memory.access_checked', 'memory.read',
                        'memory.protected_created', 'memory.protected_forgotten')
             OR (e.type = 'access.denied' AND e.payload->>'operation' IN ('memory.recall', 'memory.write')))
    ), trace_rows AS (
      SELECT 'trace:' || c.run_id || ':' || evidence.action || ':' || evidence.memory_id AS id,
        c.created_at AS occurred_at, 'bot' AS actor_kind, r.bot_id AS actor_id,
        NULL::text AS actor_via, evidence.action,
        'recorded' AS outcome, evidence.memory_id, m.scope_id, c.run_id,
        NULL::text AS category, NULL::uuid AS approval_id, NULL::integer AS count,
        NULL::text AS reason, 'run_trace' AS source, false AS protected
      FROM public.context_traces c
      JOIN public.runs r ON (r.owner_kind, r.owner_id, r.id) = (c.owner_kind, c.owner_id, c.run_id)
      CROSS JOIN LATERAL (
        SELECT recalled.id AS memory_id, 'recalled' AS action FROM unnest(c.recalled_item_ids) recalled(id)
        UNION
        SELECT used.id AS memory_id, 'used' AS action FROM unnest(c.used_item_ids) used(id)
        WHERE used.id = ANY(c.recalled_item_ids) OR EXISTS (
          SELECT 1 FROM jsonb_array_elements(c.blocks) AS block(piece)
          WHERE block.piece->>'id' = used.id::text
            AND block.piece->>'kind' NOT IN ('episode', 'message', 'pin', 'plugin')
        )
      ) evidence
      LEFT JOIN public.memory_items m
        ON m.id = evidence.memory_id
          AND ((m.owner_kind = 'user' AND m.owner_id = $1)
               OR (m.owner_kind = 'group' AND m.owner_id = ANY($9::uuid[])))
      WHERE c.owner_kind = 'user' AND c.owner_id = $1 AND c.created_at > $10 AND c.created_at <= $3
    ), audit_unscoped AS (
      SELECT * FROM event_rows
      UNION ALL SELECT * FROM trace_rows
    ), audit AS (
      SELECT * FROM audit_unscoped
      WHERE $7::text IS NULL OR scope_id = $7 OR starts_with(scope_id, $7 || '/')
    ), matching_page AS (
      SELECT * FROM audit
      WHERE ($4::timestamptz IS NULL OR (occurred_at, id COLLATE "C") < ($4, $5::text COLLATE "C"))
        AND CASE $11::text
          WHEN 'write' THEN action IN (
            'created', 'updated', 'written', 'retracted', 'protected_created', 'protected_forgotten'
          )
          WHEN 'sens' THEN category IS NOT NULL AND action = 'access'
          WHEN 'shared' THEN starts_with(scope_id, 'group:')
          WHEN 'denied' THEN outcome IN ('denied', 'approval_required', 'rejected')
          ELSE TRUE
        END
      ORDER BY occurred_at DESC, id COLLATE "C" DESC
      LIMIT $6
    )
    SELECT COALESCE((SELECT jsonb_agg(to_jsonb(p) ORDER BY p.occurred_at DESC, p.id COLLATE "C" DESC)
      FROM matching_page p), '[]'::jsonb) AS items,
      CASE WHEN $4::timestamptz IS NULL THEN (
        SELECT jsonb_build_object(
          'from_at', $12::timestamptz, 'to_at', $3::timestamptz,
          'recalled', count(*) FILTER (WHERE action = 'recalled'),
          'direct_reads', count(*) FILTER (WHERE action = 'read' AND outcome = 'allowed'),
          'written', count(*) FILTER (WHERE action IN ('created', 'written', 'protected_created')),
          'updated', count(*) FILTER (WHERE action = 'updated'),
          'sensitive_reads', count(*) FILTER (WHERE category IS NOT NULL AND action = 'access'
            AND outcome IN ('allowed', 'denied', 'approved', 'rejected')),
          'sensitive_approved', count(*) FILTER (WHERE category IS NOT NULL AND outcome = 'approved'),
          'sensitive_denied', count(*) FILTER (WHERE category IS NOT NULL
            AND outcome IN ('denied', 'rejected')),
          'shared_recalled', count(*) FILTER (WHERE action = 'recalled' AND starts_with(scope_id, 'group:')),
          'attention', count(*) FILTER (WHERE outcome IN ('denied', 'approval_required', 'rejected'))
        )
        FROM audit WHERE occurred_at >= $12
      ) END AS summary
"""


@dataclass(frozen=True, slots=True)
class MemoryAuditEntry:
    id: str
    occurred_at: datetime
    actor_kind: ActorKind
    actor_id: UUID | None
    actor_via: ActorVia | None
    action: AuditAction
    outcome: AuditOutcome
    memory_id: UUID | None
    scope_id: str | None
    run_id: UUID | None
    category: SensitiveCategory | None
    approval_id: UUID | None
    count: int | None
    reason: str | None
    source: AuditSource
    protected: bool = False


@dataclass(frozen=True, slots=True)
class MemoryAuditSummary:
    from_at: datetime
    to_at: datetime
    recalled: int
    direct_reads: int
    written: int
    updated: int
    sensitive_reads: int
    sensitive_approved: int
    sensitive_denied: int
    shared_recalled: int
    attention: int


_ENTRIES = TypeAdapter(list[MemoryAuditEntry])
_SUMMARY = TypeAdapter(MemoryAuditSummary)


class PostgresMemoryAudit:
    def __init__(self, database: Database) -> None:
        self._database = database

    @tenant_query
    async def page(
        self,
        ctx: TenantContext,
        now: datetime,
        before: AuditCursor | None,
        limit: int,
        *,
        retention_days: Literal[180, 365] = 180,
        audit_filter: AuditFilter = "all",
        scope_id: str | None = None,
    ) -> tuple[list[MemoryAuditEntry], MemoryAuditSummary | None]:
        if not 1 <= limit <= 101 or retention_days not in (180, 365):
            raise ValueError("Invalid memory audit bounds")
        before_at, before_id = before if before is not None else (None, None)
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(
                _PAGE,
                ctx.user_id,
                now - timedelta(days=retention_days),
                now,
                before_at,
                before_id,
                limit,
                scope_id,
                [f"group:{group}" for group in ctx.group_ids],
                list(ctx.group_ids),
                now - timedelta(days=TRACE_RETENTION_DAYS),
                audit_filter,
                now - _SUMMARY_WINDOW,
            )
        if row is None:
            raise RuntimeError("Memory audit returned no result")
        summary = _SUMMARY.validate_python(row["summary"]) if row["summary"] is not None else None
        return _ENTRIES.validate_python(row["items"]), summary
