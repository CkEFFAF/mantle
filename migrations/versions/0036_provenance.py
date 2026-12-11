"""Keep provenance in event replay and preserve trust on derived snapshots."""

from alembic import op

from migrations.rls import maintenance

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None

_SINCE = "admin.events_since(xid8, bigint, integer)"


def _replace_events_since(*, provenance: bool) -> None:
    with maintenance():
        op.execute(f"DROP FUNCTION {_SINCE}")
    column = ", provenance jsonb" if provenance else ""
    value = ", e.provenance" if provenance else ""
    op.execute(
        f"""
        CREATE FUNCTION admin.events_since(p_xid xid8, p_id bigint, p_limit integer)
        RETURNS TABLE (
          xid xid8, id bigint, ts timestamptz, owner_kind public.owner_kind, owner_id uuid,
          scope_id text, type text, actor jsonb, payload jsonb, trust public.trust_level,
          request_id uuid{column}
        )
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
          IF p_xid IS NULL OR p_id IS NULL OR p_id < 0
             OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 500 THEN
            RAISE EXCEPTION 'Invalid event position' USING ERRCODE = 'invalid_parameter_value';
          END IF;
          RETURN QUERY
          SELECT e.xid, e.id, e.ts, e.owner_kind, e.owner_id, e.scope_id, e.type, e.actor,
                 e.payload, e.trust, e.request_id{value}
          FROM public.events AS e
          WHERE (e.xid, e.id) > (p_xid, p_id)
            AND e.xid < pg_catalog.pg_snapshot_xmin(pg_catalog.pg_current_snapshot())
          ORDER BY e.xid, e.id
          LIMIT p_limit;
        END $$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {_SINCE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {_SINCE} TO mantle_app")
    op.execute("GRANT CREATE ON SCHEMA admin TO mantle_maintenance")
    op.execute(f"ALTER FUNCTION {_SINCE} OWNER TO mantle_maintenance")
    op.execute("REVOKE CREATE ON SCHEMA admin FROM mantle_maintenance")


def upgrade() -> None:
    for table in ("events", "summaries", "record_versions"):
        op.execute(
            f"""
            ALTER TABLE public.{table}
            ADD COLUMN provenance jsonb NOT NULL DEFAULT '{{}}'
              CHECK (pg_catalog.jsonb_typeof(provenance) = 'object')
            """
        )
    for table in ("summaries", "record_versions"):
        op.execute(
            f"ALTER TABLE public.{table} ADD COLUMN trust public.trust_level "
            "NOT NULL DEFAULT 'untrusted'"
        )
    op.execute("GRANT INSERT (provenance) ON public.events TO mantle_app")
    _replace_events_since(provenance=True)


def downgrade() -> None:
    _replace_events_since(provenance=False)
    for table in ("record_versions", "summaries"):
        op.execute(f"ALTER TABLE public.{table} DROP COLUMN trust, DROP COLUMN provenance")
    op.execute("ALTER TABLE public.events DROP COLUMN provenance")
