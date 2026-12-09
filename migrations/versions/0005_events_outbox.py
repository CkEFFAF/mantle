"""Add the tenant event log and durable outbox cursors."""

from alembic import op

from migrations.rls import enable_tenant_rls, maintenance, protect_owner

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def _create_events() -> None:
    op.execute(
        """
        CREATE TABLE public.events (
          id bigint GENERATED ALWAYS AS IDENTITY (CACHE 1),
          ts timestamptz NOT NULL,
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          scope_id text COLLATE "C",
          actor jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(actor) = 'object'),
          type text NOT NULL,
          payload jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(payload) = 'object'),
          trust public.trust_level NOT NULL DEFAULT 'internal',
          request_id uuid,
          PRIMARY KEY (id, ts),
          CONSTRAINT events_scope_path_check CHECK (
            scope_id IS NULL
            OR (
              pg_catalog.split_part(scope_id, '/', 1) = owner_kind::text || ':' || owner_id::text
              AND scope_id COLLATE "C" ~ (
                '^[a-z0-9:-]+'
                '(/((user|group|global|domain|project|task|agent|device|session):)?[a-z0-9-]{1,64})*$'
              )
            )
          ),
          CONSTRAINT events_type_shape_check CHECK (
            pg_catalog.char_length(type) <= 128
            AND type COLLATE "C" ~ '^[a-z][a-z0-9_]*([.][a-z][a-z0-9_]*)+$'
          )
        ) PARTITION BY RANGE (ts)
        """
    )
    op.execute("CREATE INDEX events_owner_id_idx ON public.events (owner_id, id)")
    op.execute("CREATE INDEX events_owner_scope_idx ON public.events (owner_id, scope_id, id)")
    op.execute("CREATE INDEX events_owner_type_idx ON public.events (owner_id, type, id)")
    op.execute("CREATE INDEX events_ts_brin_idx ON public.events USING brin (ts)")
    enable_tenant_rls("events")
    protect_owner("events")
    op.execute(
        """
        ALTER POLICY tenant_insert ON public.events WITH CHECK (
          (owner_kind = 'user'
           AND owner_id = NULLIF(pg_catalog.current_setting('mantle.user_id', true), '')::uuid)
          OR (owner_kind = 'group'
              AND public.mantle_can_read(owner_kind, owner_id)
              AND owner_id = ANY (
                NULLIF(pg_catalog.current_setting('mantle.group_write_ids', true), '')::uuid[]
              ))
        )
        """
    )
    op.execute("GRANT SELECT ON public.events TO mantle_app")
    # The writer cannot override the generated id or mutate existing audit entries.
    op.execute(
        """
        GRANT INSERT (ts, owner_kind, owner_id, scope_id, actor, type, payload, trust, request_id)
        ON public.events TO mantle_app
        """
    )


def _create_event_triggers() -> None:
    # Sequence values are assigned before a row trigger. A statement trigger serializes
    # their allocation through commit so a durable last-id cursor cannot skip a delayed row.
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
    op.execute(
        """
        CREATE FUNCTION public.mantle_notify_event_append() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
          PERFORM pg_catalog.pg_notify('mantle_events', NEW.id::text);
          RETURN NULL;
        END $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.mantle_lock_event_append(), "
        "public.mantle_notify_event_append() FROM PUBLIC"
    )
    op.execute(
        """
        CREATE TRIGGER events_order_append BEFORE INSERT ON public.events FOR EACH STATEMENT
        EXECUTE FUNCTION public.mantle_lock_event_append()
        """
    )
    op.execute(
        """
        CREATE TRIGGER events_notify_append AFTER INSERT ON public.events FOR EACH ROW
        EXECUTE FUNCTION public.mantle_notify_event_append()
        """
    )


def _create_initial_partitions() -> None:
    # Calculate boundaries in PostgreSQL so online and offline migration SQL use the same clock.
    op.execute(
        """
        DO $$
        DECLARE
          month_start timestamp := pg_catalog.date_trunc('month', now() AT TIME ZONE 'UTC');
          next_month timestamp;
          partition_name text;
        BEGIN
          FOR month_offset IN 1..2 LOOP
            next_month := month_start + interval '1 month';
            partition_name := 'events_' || pg_catalog.to_char(month_start, 'YYYY_MM');
            EXECUTE pg_catalog.format(
              'CREATE TABLE public.%I PARTITION OF public.events FOR VALUES FROM (%L) TO (%L)',
              partition_name, month_start AT TIME ZONE 'UTC', next_month AT TIME ZONE 'UTC'
            );
            EXECUTE pg_catalog.format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', partition_name);
            EXECUTE pg_catalog.format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY', partition_name);
            EXECUTE pg_catalog.format(
              'CREATE POLICY tenant ON public.%I FOR SELECT TO mantle_app '
              'USING (public.mantle_can_read(owner_kind, owner_id))',
              partition_name
            );
            EXECUTE pg_catalog.format(
              'REVOKE ALL ON TABLE public.%I FROM PUBLIC, mantle_app', partition_name
            );
            month_start := next_month;
          END LOOP;
        END $$
        """
    )


def _create_outbox_functions() -> None:
    op.execute(
        """
        CREATE TABLE admin.event_cursors (
          consumer text PRIMARY KEY CHECK (consumer ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$'),
          last_event_id bigint NOT NULL CHECK (last_event_id >= 0),
          updated_at timestamptz NOT NULL
        )
        """
    )
    op.execute("REVOKE ALL ON TABLE admin.event_cursors FROM PUBLIC, mantle_app")
    op.execute("GRANT SELECT ON TABLE admin.event_cursors TO mantle_backup")
    op.execute(
        """
        CREATE FUNCTION admin.cursor(p_consumer text) RETURNS bigint
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
          IF p_consumer IS NULL OR p_consumer !~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$' THEN
            RAISE EXCEPTION 'Invalid event consumer' USING ERRCODE = 'invalid_parameter_value';
          END IF;
          RETURN COALESCE((SELECT saved.last_event_id FROM admin.event_cursors AS saved
                           WHERE saved.consumer = p_consumer), 0);
        END $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION admin.advance_cursor(p_consumer text, p_last_id bigint) RETURNS bigint
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE effective_id bigint;
        BEGIN
          IF p_consumer IS NULL OR p_consumer !~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$'
             OR p_last_id IS NULL OR p_last_id < 0 THEN
            RAISE EXCEPTION 'Invalid event cursor' USING ERRCODE = 'invalid_parameter_value';
          END IF;
          INSERT INTO admin.event_cursors AS saved (consumer, last_event_id, updated_at)
          VALUES (p_consumer, p_last_id, pg_catalog.statement_timestamp())
          ON CONFLICT (consumer) DO UPDATE
          SET last_event_id = GREATEST(saved.last_event_id, EXCLUDED.last_event_id),
              updated_at = CASE WHEN EXCLUDED.last_event_id > saved.last_event_id
                                THEN EXCLUDED.updated_at ELSE saved.updated_at END
          RETURNING saved.last_event_id INTO effective_id;
          RETURN effective_id;
        END $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION admin.events_after(p_after bigint, p_limit integer)
        RETURNS TABLE (id bigint, owner_kind public.owner_kind, owner_id uuid, scope_id text, type text)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
          IF p_after IS NULL OR p_after < 0 OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 200 THEN
            RAISE EXCEPTION 'Invalid event batch' USING ERRCODE = 'invalid_parameter_value';
          END IF;
          RETURN QUERY SELECT e.id, e.owner_kind, e.owner_id, e.scope_id, e.type
          FROM public.events AS e WHERE e.id > p_after ORDER BY e.id LIMIT p_limit;
        END $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION admin.cursor(text), admin.advance_cursor(text, bigint), "
        "admin.events_after(bigint, integer) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION admin.cursor(text), admin.advance_cursor(text, bigint), "
        "admin.events_after(bigint, integer) TO mantle_app"
    )
    # FORCE RLS applies to the normal function owner. Only the metadata reader adopts
    # the existing NOLOGIN maintenance role, which already has SELECT on public tables.
    op.execute("GRANT USAGE, CREATE ON SCHEMA admin TO mantle_maintenance")
    op.execute("ALTER FUNCTION admin.events_after(bigint, integer) OWNER TO mantle_maintenance")
    op.execute("REVOKE CREATE ON SCHEMA admin FROM mantle_maintenance")


def upgrade() -> None:
    _create_events()
    _create_event_triggers()
    _create_initial_partitions()
    _create_outbox_functions()


def downgrade() -> None:
    with maintenance():
        op.execute("DROP FUNCTION admin.events_after(bigint, integer)")
    op.execute("REVOKE USAGE ON SCHEMA admin FROM mantle_maintenance")
    op.execute("DROP FUNCTION admin.advance_cursor(text, bigint), admin.cursor(text)")
    op.execute("DROP TABLE admin.event_cursors")
    op.execute("DROP TABLE public.events")
    op.execute(
        "DROP FUNCTION public.mantle_notify_event_append(), public.mantle_lock_event_append()"
    )
