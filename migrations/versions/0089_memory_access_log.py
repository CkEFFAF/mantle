"""Append-only W-08 access audit, separate from legacy event and trace queries."""

from alembic import op

from migrations.rls import enable_tenant_rls, maintenance, protect_owner

revision = "0089"
down_revision = "0088"
branch_labels = None
depends_on = None


def _create_ledger() -> None:
    op.execute("""
        CREATE TABLE public.memory_access_log (
            id uuid NOT NULL,
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind IN ('user', 'group')),
            owner_id uuid NOT NULL,
            at timestamptz NOT NULL CHECK (isfinite(at)),
            actor jsonb NOT NULL,
            op text NOT NULL CHECK (op IN ('recall', 'read', 'write', 'edit', 'share', 'propose',
                'approve', 'reject', 'reveal_sensitive', 'export', 'forget')),
            memory_ids uuid[] NOT NULL CHECK (
                cardinality(memory_ids) <= 32 AND coalesce(array_ndims(memory_ids), 1) = 1
                AND array_position(memory_ids, NULL) IS NULL
            ),
            scope_id text,
            context jsonb,
            decision text NOT NULL
                CHECK (decision IN ('allow', 'deny', 'ask', 'approved_once', 'approved_always')),
            reason text CHECK (reason IN (
                'sensitive_requires_approval', 'reader_not_allowed', 'audit_export',
                'compiler_candidates', 'visibility_check', 'learning_projection'
            )),
            PRIMARY KEY (owner_id, at, id),
            CONSTRAINT access_scope_owner CHECK (
                scope_id IS NULL OR (length(scope_id) <= 1024 AND (
                    scope_id = owner_kind::text || ':' || owner_id::text
                    OR starts_with(scope_id, owner_kind::text || ':' || owner_id::text || '/')
                ))
            ),
            CONSTRAINT access_actor_shape CHECK ((
                jsonb_typeof(actor) = 'object'
                AND (actor - 'kind' - 'id' - 'user_id') = '{}'::jsonb
                AND actor->>'kind' IN ('user', 'bot', 'member_bot', 'system', 'token')
                AND actor->>'id' ~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
                AND (NOT (actor ? 'user_id') OR
                    actor->>'user_id' ~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$')
            ) IS TRUE),
            CONSTRAINT access_context_shape CHECK (context IS NULL OR (
                jsonb_typeof(context) = 'object'
                AND (context - 'kind' - 'id') = '{}'::jsonb
                AND context->>'kind' IN ('run', 'task', 'routine', 'conversation', 'import', 'maintenance')
                AND context->>'id' ~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
            ) IS TRUE)
        ) PARTITION BY RANGE (at);

        -- The primary key also serves reverse scans by owner and time.
        CREATE INDEX memory_access_log_actor_idx
            ON public.memory_access_log (owner_id, (actor->>'id'), at DESC);
        CREATE INDEX memory_access_log_actor_user_idx
            ON public.memory_access_log (owner_id, (actor->>'user_id'), at DESC);
        CREATE INDEX memory_access_log_memories_idx
            ON public.memory_access_log USING gin (memory_ids);
    """)
    enable_tenant_rls("memory_access_log")
    protect_owner("memory_access_log")
    op.execute("""
        CREATE FUNCTION public.mantle_memory_access_actor_matches(a jsonb)
        RETURNS boolean LANGUAGE sql STABLE PARALLEL SAFE AS $$
            SELECT CASE a->>'kind'
                WHEN 'user' THEN a->>'id'=NULLIF(pg_catalog.current_setting('mantle.user_id',true),'')
                    AND (NOT (a ? 'user_id')
                         OR a->>'user_id'=NULLIF(pg_catalog.current_setting('mantle.user_id',true),''))
                WHEN 'bot' THEN a->>'user_id'=NULLIF(pg_catalog.current_setting('mantle.user_id',true),'')
                WHEN 'member_bot' THEN a->>'user_id'=NULLIF(pg_catalog.current_setting('mantle.user_id',true),'')
                WHEN 'token' THEN a->>'user_id'=NULLIF(pg_catalog.current_setting('mantle.user_id',true),'')
                ELSE false END
        $$;
        REVOKE ALL ON FUNCTION public.mantle_memory_access_actor_matches(jsonb) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.mantle_memory_access_actor_matches(jsonb) TO mantle_app;

        ALTER POLICY tenant ON public.memory_access_log USING (
            CASE owner_kind
                WHEN 'user' THEN owner_id = (
                    SELECT NULLIF(pg_catalog.current_setting('mantle.user_id', true), '')::uuid
                )
                WHEN 'group' THEN public.mantle_can_read(owner_kind, owner_id)
                    AND public.mantle_memory_space_role(owner_id) IS NOT NULL
                    AND (public.mantle_memory_space_role(owner_id) = 'owner'
                        OR public.mantle_memory_access_actor_matches(actor))
                ELSE false
            END
        );
        ALTER POLICY tenant_insert ON public.memory_access_log WITH CHECK (
            public.mantle_can_read(owner_kind, owner_id)
            AND CASE owner_kind
                WHEN 'user' THEN actor->>'kind' <> 'member_bot' AND (
                    public.mantle_memory_access_actor_matches(actor)
                    OR (actor->>'kind' = 'system' AND (
                        NOT (actor ? 'user_id') OR
                        actor->>'user_id'=NULLIF(pg_catalog.current_setting('mantle.user_id',true),'')
                    ))
                )
                WHEN 'group' THEN (
                    public.mantle_memory_space_role(owner_id) IS NOT NULL
                    OR (
                        -- Groups imported before 0018 can have an active root scope but no
                        -- membership registry. Accept only their actor's own audit insert.
                        EXISTS (SELECT FROM public.scopes s
                            WHERE s.owner_kind='group' AND s.owner_id=memory_access_log.owner_id
                            AND s.id='group:'||s.owner_id::text AND s.status='active')
                        AND NOT EXISTS (SELECT FROM public.groups g
                            WHERE g.id=memory_access_log.owner_id)
                    )
                )
                    AND public.mantle_memory_access_actor_matches(actor)
                ELSE false END
        );
        DROP POLICY tenant_update ON public.memory_access_log;
        DROP POLICY tenant_delete ON public.memory_access_log;
        REVOKE ALL ON public.memory_access_log FROM PUBLIC, mantle_app;
        GRANT SELECT, INSERT ON public.memory_access_log TO mantle_app;

        -- Accept delayed events and clock skew between the worker and application.
        -- The partition rotation task moves current rows and expires old fallback rows.
        CREATE TABLE public.memory_access_log_default PARTITION OF public.memory_access_log DEFAULT;
        ALTER TABLE public.memory_access_log_default ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.memory_access_log_default FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant ON public.memory_access_log_default FOR SELECT TO mantle_app USING (false);
        REVOKE ALL ON public.memory_access_log_default FROM PUBLIC, mantle_app;

        GRANT CREATE ON SCHEMA public TO mantle_maintenance;
        ALTER TABLE public.memory_access_log_default OWNER TO mantle_maintenance;
        ALTER TABLE public.memory_access_log OWNER TO mantle_maintenance;
        REVOKE CREATE ON SCHEMA public FROM mantle_maintenance;
    """)


def _maintenance_functions() -> None:
    op.execute("""
        CREATE FUNCTION admin.rotate_memory_access_partitions()
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp AS $$
        DECLARE
            cutoff timestamptz := statement_timestamp() - interval '4320 hours';
            month_start timestamp := date_trunc('month', cutoff AT TIME ZONE 'UTC');
            last_month timestamp := date_trunc('month', statement_timestamp() AT TIME ZONE 'UTC')
                                    + interval '2 months';
            next_month timestamp;
            partition_name text;
        BEGIN
            FOR partition_name IN
                SELECT c.relname FROM pg_inherits i
                JOIN pg_class c ON c.oid=i.inhrelid
                WHERE i.inhparent='public.memory_access_log'::regclass
                  AND c.relnamespace='public'::regnamespace
                  AND c.relname ~ '^memory_access_log_[0-9]{4}_[0-9]{2}$'
            LOOP
                IF to_date(right(partition_name, 7), 'YYYY_MM') + interval '1 month'
                    <= cutoff AT TIME ZONE 'UTC' THEN
                    EXECUTE format('DROP TABLE public.%I', partition_name);
                END IF;
            END LOOP;

            -- Full expired months were dropped above. Trim the partial month
            -- and any delayed writes in the fallback partition to the same cutoff.
            DELETE FROM public.memory_access_log WHERE at < cutoff;
            WHILE month_start <= last_month LOOP
                next_month := month_start + interval '1 month';
                partition_name := 'memory_access_log_' || to_char(month_start, 'YYYY_MM');
                IF NOT EXISTS (
                    SELECT FROM pg_inherits WHERE inhparent='public.memory_access_log'::regclass
                    AND inhrelid=to_regclass(format('public.%I', partition_name))
                ) THEN
                    -- Block writers before draining the fallback range so ATTACH cannot race an
                    -- insert. This lock is only acquired while changing the partition layout.
                    LOCK TABLE ONLY public.memory_access_log IN ACCESS EXCLUSIVE MODE;
                    EXECUTE format(
                        'CREATE TABLE public.%I (LIKE public.memory_access_log INCLUDING CONSTRAINTS)',
                        partition_name);
                    EXECUTE format(
                        'WITH moved AS (
                            DELETE FROM public.memory_access_log_default
                            WHERE at >= $1 AND at < $2 RETURNING *
                        ) INSERT INTO public.%I SELECT * FROM moved', partition_name)
                        USING month_start AT TIME ZONE 'UTC', next_month AT TIME ZONE 'UTC';
                    EXECUTE format(
                        'ALTER TABLE public.memory_access_log ATTACH PARTITION public.%I
                        FOR VALUES FROM (%L) TO (%L)',
                        partition_name, month_start AT TIME ZONE 'UTC', next_month AT TIME ZONE 'UTC'
                    );
                    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', partition_name);
                    EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY', partition_name);
                    EXECUTE format(
                        'CREATE POLICY tenant ON public.%I FOR SELECT TO mantle_app USING (false)',
                        partition_name);
                    EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC, mantle_app', partition_name);
                    EXECUTE format('GRANT SELECT ON public.%I TO mantle_backup', partition_name);
                END IF;
                month_start := next_month;
            END LOOP;
        END
        $$;
        REVOKE ALL ON FUNCTION admin.rotate_memory_access_partitions() FROM PUBLIC, mantle_app;
        GRANT CREATE ON SCHEMA admin TO mantle_maintenance;
        ALTER FUNCTION admin.rotate_memory_access_partitions() OWNER TO mantle_maintenance;
        REVOKE CREATE ON SCHEMA admin FROM mantle_maintenance;
    """)
    with maintenance():
        op.execute(
            "GRANT EXECUTE ON FUNCTION admin.rotate_memory_access_partitions() TO mantle_owner"
        )
    op.execute("""

        CREATE FUNCTION admin.maintain_memory_access_partitions()
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        SET lock_timeout = '2s' AS $$
        BEGIN
            PERFORM pg_advisory_xact_lock(473241, 3);
            -- Partition creation needs CREATE. Keep the grant inside this transaction so
            -- no other session can observe it, and keep the role out of application code.
            GRANT CREATE ON SCHEMA public TO mantle_maintenance;
            GRANT EXECUTE ON FUNCTION public.mantle_owner_immutable() TO mantle_maintenance;
            PERFORM admin.rotate_memory_access_partitions();
            REVOKE EXECUTE ON FUNCTION public.mantle_owner_immutable() FROM mantle_maintenance;
            REVOKE CREATE ON SCHEMA public FROM mantle_maintenance;
        END
        $$;
        REVOKE ALL ON FUNCTION admin.maintain_memory_access_partitions() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION admin.maintain_memory_access_partitions() TO mantle_app;

        SELECT admin.maintain_memory_access_partitions();
    """)


def upgrade() -> None:
    _create_ledger()
    _maintenance_functions()


def downgrade() -> None:
    op.execute("DROP FUNCTION admin.maintain_memory_access_partitions()")
    op.execute("DROP FUNCTION admin.rotate_memory_access_partitions()")
    with maintenance():
        op.execute("DROP TABLE public.memory_access_log")
    op.execute("DROP FUNCTION public.mantle_memory_access_actor_matches(jsonb)")
