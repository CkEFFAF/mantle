"""Order event delivery by writing transaction instead of a global append lock.

Every event row records the id of the transaction that wrote it. A reader returns
only rows whose transaction id is below the oldest transaction still running, in
(xid, id) order. Every such transaction has ended, so no row can later appear behind
a reader's position, and writers no longer serialize on one advisory lock.
"""

from alembic import op

from migrations.rls import maintenance

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE public.events ADD COLUMN xid xid8")
    with maintenance():
        # Rows written before this revision were committed long ago; one shared value
        # keeps them ahead of every new row while preserving their id order.
        op.execute("UPDATE public.events SET xid = '1'::xid8")
    op.execute(
        "ALTER TABLE public.events ALTER COLUMN xid SET DEFAULT pg_catalog.pg_current_xact_id()"
    )
    op.execute("ALTER TABLE public.events ALTER COLUMN xid SET NOT NULL")
    op.execute("CREATE INDEX events_xid_idx ON public.events (xid, id)")
    op.execute("DROP TRIGGER events_order_append ON public.events")
    op.execute("DROP FUNCTION public.mantle_lock_event_append()")
    op.execute(
        """
        CREATE FUNCTION admin.event_watermark() RETURNS xid8
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          SELECT pg_catalog.pg_snapshot_xmin(pg_catalog.pg_current_snapshot())
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION admin.events_since(p_xid xid8, p_id bigint, p_limit integer)
        RETURNS TABLE (
          xid xid8, id bigint, ts timestamptz, owner_kind public.owner_kind, owner_id uuid,
          scope_id text, type text, actor jsonb, payload jsonb, trust public.trust_level,
          request_id uuid
        )
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
          IF p_xid IS NULL OR p_id IS NULL OR p_id < 0
             OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 500 THEN
            RAISE EXCEPTION 'Invalid event position' USING ERRCODE = 'invalid_parameter_value';
          END IF;
          RETURN QUERY
          SELECT e.xid, e.id, e.ts, e.owner_kind, e.owner_id, e.scope_id, e.type, e.actor,
                 e.payload, e.trust, e.request_id
          FROM public.events AS e
          WHERE (e.xid, e.id) > (p_xid, p_id)
            AND e.xid < pg_catalog.pg_snapshot_xmin(pg_catalog.pg_current_snapshot())
          ORDER BY e.xid, e.id
          LIMIT p_limit;
        END $$
        """
    )
    for signature in ("event_watermark()", "events_since(xid8, bigint, integer)"):
        op.execute(f"REVOKE ALL ON FUNCTION admin.{signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION admin.{signature} TO mantle_app")
    op.execute("GRANT USAGE, CREATE ON SCHEMA admin TO mantle_maintenance")
    op.execute(
        "ALTER FUNCTION admin.events_since(xid8, bigint, integer) OWNER TO mantle_maintenance"
    )
    op.execute("REVOKE CREATE ON SCHEMA admin FROM mantle_maintenance")


def downgrade() -> None:
    with maintenance():
        op.execute("DROP FUNCTION admin.events_since(xid8, bigint, integer)")
    op.execute("DROP FUNCTION admin.event_watermark()")
    op.execute(
        """
        CREATE FUNCTION public.mantle_lock_event_append() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
          PERFORM pg_catalog.pg_advisory_xact_lock(473241, 1);
          RETURN NULL;
        END $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION public.mantle_lock_event_append() FROM PUBLIC")
    op.execute(
        """
        CREATE TRIGGER events_order_append BEFORE INSERT ON public.events FOR EACH STATEMENT
        EXECUTE FUNCTION public.mantle_lock_event_append()
        """
    )
    op.execute("DROP INDEX public.events_xid_idx")
    op.execute("ALTER TABLE public.events DROP COLUMN xid")
