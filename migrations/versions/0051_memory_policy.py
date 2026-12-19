"""Store per-user memory lifecycle preferences."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0051"
down_revision = "0050b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.memory_policies (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
          owner_id uuid NOT NULL,
          automatic_extraction boolean NOT NULL DEFAULT true,
          maintenance_hour smallint DEFAULT 3 CHECK (maintenance_hour IN (3, 5)),
          decay_observations boolean NOT NULL DEFAULT false,
          audit_retention_days smallint NOT NULL DEFAULT 180 CHECK (audit_retention_days IN (180, 365)),
          version integer NOT NULL DEFAULT 0 CHECK (version >= 0),
          PRIMARY KEY (owner_id,owner_kind)
        )
    """)
    enable_tenant_rls("memory_policies")
    protect_owner("memory_policies")
    op.execute("""
        GRANT SELECT, INSERT, UPDATE ON public.memory_policies TO mantle_app;
        GRANT SELECT (owner_id, owner_kind, maintenance_hour)
          ON public.memory_policies TO mantle_maintenance;

        CREATE FUNCTION admin.due_memory_maintenance(
          p_hour timestamptz, p_after uuid, p_catch_up boolean, p_limit integer
        )
        RETURNS TABLE (id uuid, day date, at timestamptz, maintenance_hour smallint)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          WITH slots AS (
            SELECT u.id, coalesce(u.time_zone,'UTC') AS zone,
                (p_hour AT TIME ZONE coalesce(u.time_zone,'UTC'))::date AS day,
                CASE WHEN p.owner_id IS NULL THEN 3::smallint ELSE p.maintenance_hour END AS hour
            FROM auth.users u LEFT JOIN public.memory_policies p
              ON p.owner_id=u.id AND p.owner_kind='user'
            WHERE u.status='active' AND (p_after IS NULL OR u.id>p_after)
              AND nullif(current_setting('mantle.user_id', true), '') IS NULL
          ), due AS (
            SELECT slots.id,slots.day,slots.hour,
              (slots.day + make_time(coalesce(slots.hour,3),0,0)) AT TIME ZONE slots.zone AS at
            FROM slots
          )
          SELECT due.id,due.day,due.at,due.hour FROM due
            WHERE due.at < p_hour + interval '1 hour' AND (p_catch_up OR due.at >= p_hour)
            ORDER BY due.id LIMIT least(greatest(p_limit,1),200)
        $$;
        GRANT CREATE ON SCHEMA admin TO mantle_maintenance;
        ALTER FUNCTION admin.due_memory_maintenance(timestamptz,uuid,boolean,integer)
          OWNER TO mantle_maintenance;
        REVOKE CREATE ON SCHEMA admin FROM mantle_maintenance;
        REVOKE ALL ON FUNCTION admin.due_memory_maintenance(timestamptz,uuid,boolean,integer)
          FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION admin.due_memory_maintenance(timestamptz,uuid,boolean,integer)
          TO mantle_app;
    """)


def downgrade() -> None:
    op.execute("""
        DROP FUNCTION admin.due_memory_maintenance(timestamptz,uuid,boolean,integer);
        DELETE FROM admin.jobs WHERE kind='memory.nightly' AND completed_at IS NULL
          AND payload ? 'maintenance_hour';
        DROP TABLE public.memory_policies;
    """)
