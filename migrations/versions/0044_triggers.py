"""Tenant-owned triggers, deduplication receipts and a commit-safe dispatcher position."""

from alembic import op

from migrations.rls import enable_tenant_rls, maintenance, protect_owner

revision = "0044"
down_revision = "0043a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.triggers (
            id uuid PRIMARY KEY,
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            bot_id uuid NOT NULL,
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
            kind text NOT NULL CHECK (kind IN ('schedule','event','absence','webhook','manual')),
            spec jsonb NOT NULL CHECK (jsonb_typeof(spec)='object'),
            task_template jsonb NOT NULL CHECK (jsonb_typeof(task_template)='object'),
            enabled boolean NOT NULL,
            next_fire_at timestamptz,
            observation_slot timestamptz,
            observation_xid xid8,
            retry_at timestamptz,
            last_fired_at timestamptz,
            last_result text,
            fire_count bigint NOT NULL DEFAULT 0,
            failure_streak integer NOT NULL DEFAULT 0,
            webhook_secret_hash bytea CHECK (octet_length(webhook_secret_hash)=32),
            hook_hits timestamptz[] NOT NULL DEFAULT '{}' CHECK (cardinality(hook_hits)<=60),
            version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL,
            armed_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            deleted_at timestamptz,
            UNIQUE(id,owner_kind,owner_id),
            FOREIGN KEY (bot_id,owner_kind,owner_id)
              REFERENCES public.bots(id,owner_kind,owner_id) ON DELETE CASCADE,
            CHECK ((kind='webhook' AND deleted_at IS NULL)=(webhook_secret_hash IS NOT NULL)),
            CHECK (deleted_at IS NULL OR NOT enabled)
        )
    """)
    op.execute(
        "CREATE INDEX triggers_owner_bot_idx ON public.triggers(owner_id, bot_id, id) WHERE deleted_at IS NULL"
    )
    op.execute(
        "CREATE INDEX triggers_owner_event_idx ON public.triggers(owner_id,(spec->>'event_type')) WHERE enabled AND kind='event'"
    )
    op.execute(
        "CREATE INDEX triggers_due_idx ON public.triggers(next_fire_at,id) WHERE enabled AND next_fire_at IS NOT NULL"
    )
    op.execute("""
        ALTER TABLE public.tasks ADD CONSTRAINT tasks_trigger_owner_fk
        FOREIGN KEY (trigger_id,owner_kind,owner_id)
        REFERENCES public.triggers(id,owner_kind,owner_id)
    """)
    op.execute(
        "CREATE INDEX tasks_owner_trigger_idx ON public.tasks(owner_id,trigger_id) WHERE trigger_id IS NOT NULL"
    )
    op.execute("""
        CREATE TABLE public.trigger_fires (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            trigger_id uuid NOT NULL,
            dedupe_key text NOT NULL CHECK(length(dedupe_key) BETWEEN 1 AND 128),
            fired_at timestamptz NOT NULL,
            task_id uuid,
            outcome text NOT NULL CHECK (outcome IN ('queued','failed','done','cancelled','skipped')),
            generation integer NOT NULL,
            context jsonb CHECK(context IS NULL OR (context ?& ARRAY['kid','sealed'] AND octet_length(context::text)<100000)),
            PRIMARY KEY (owner_id,trigger_id,dedupe_key),
            UNIQUE(owner_id,task_id),
            FOREIGN KEY (trigger_id,owner_kind,owner_id)
              REFERENCES public.triggers(id,owner_kind,owner_id) ON DELETE CASCADE,
            FOREIGN KEY (task_id,owner_kind,owner_id)
              REFERENCES public.tasks(id,owner_kind,owner_id) ON DELETE CASCADE
        )
    """)
    op.execute(
        "CREATE INDEX trigger_fires_owner_time_idx ON public.trigger_fires(owner_id,trigger_id,fired_at DESC,dedupe_key)"
    )
    for table in ("triggers", "trigger_fires"):
        enable_tenant_rls(table)
        protect_owner(table)
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.triggers TO mantle_app")
    op.execute("GRANT SELECT, INSERT, UPDATE(outcome) ON public.trigger_fires TO mantle_app")
    op.execute("GRANT SELECT ON public.triggers,public.trigger_fires TO mantle_backup")
    op.execute("GRANT SELECT ON public.triggers TO mantle_maintenance")
    op.execute("""
        CREATE FUNCTION public.mantle_due_triggers(p_now timestamptz,p_limit integer)
        RETURNS TABLE(owner_id uuid,trigger_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
          WITH due AS (
            SELECT t.owner_id,t.id,t.next_fire_at,t.last_fired_at,
              t.next_fire_at<p_now-interval '5 seconds' AS late,
              row_number() OVER (PARTITION BY t.owner_id ORDER BY
                (t.next_fire_at<p_now-interval '5 seconds'),t.next_fire_at,t.id) AS turn
            FROM public.triggers t
            WHERE t.enabled AND t.next_fire_at<=p_now
              AND (t.retry_at IS NULL OR t.retry_at<=p_now)
          )
          SELECT d.owner_id,d.id FROM due d
          ORDER BY d.turn,d.late,d.last_fired_at NULLS FIRST,d.next_fire_at,d.id
          LIMIT LEAST(500,GREATEST(0,p_limit))
        $$
    """)
    op.execute("""
        CREATE FUNCTION public.mantle_hook_identity(p_id uuid)
        RETURNS TABLE(owner_id uuid, digest bytea)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
          SELECT t.owner_id,t.webhook_secret_hash FROM public.triggers t
          WHERE t.id=p_id AND t.kind='webhook' AND t.enabled AND t.deleted_at IS NULL
        $$
    """)
    op.execute("GRANT CREATE ON SCHEMA public TO mantle_maintenance")
    for signature in (
        "public.mantle_due_triggers(timestamptz,integer)",
        "public.mantle_hook_identity(uuid)",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO mantle_app")
        op.execute(f"ALTER FUNCTION {signature} OWNER TO mantle_maintenance")
    op.execute("REVOKE CREATE ON SCHEMA public FROM mantle_maintenance")
    op.execute("""
        CREATE TABLE admin.trigger_dispatch (
            singleton boolean PRIMARY KEY CHECK(singleton),
            xid xid8 NOT NULL,
            event_id bigint NOT NULL CHECK(event_id>=0)
        )
    """)
    op.execute("REVOKE ALL ON admin.trigger_dispatch FROM PUBLIC, mantle_app")
    op.execute("GRANT SELECT ON admin.trigger_dispatch TO mantle_backup")
    op.execute("INSERT INTO admin.trigger_dispatch VALUES (true,admin.event_watermark(),0)")
    op.execute("""
        CREATE FUNCTION admin.trigger_position()
        RETURNS TABLE(xid text,event_id bigint)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
          SELECT d.xid::text,d.event_id FROM admin.trigger_dispatch d
        $$
    """)
    op.execute("""
        CREATE FUNCTION admin.advance_trigger_position(p_xid text,p_id bigint) RETURNS void
        LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
          UPDATE admin.trigger_dispatch d SET xid=p_xid::xid8,event_id=p_id
          WHERE (d.xid,d.event_id)<(p_xid::xid8,p_id) AND p_id>0
            AND EXISTS (SELECT 1 FROM pg_catalog.pg_locks
              WHERE pid=pg_catalog.pg_backend_pid() AND locktype='advisory'
                AND classid=473241 AND objid=10 AND objsubid=2 AND granted)
        $$
    """)
    for signature in ("admin.trigger_position()", "admin.advance_trigger_position(text,bigint)"):
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO mantle_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION admin.advance_trigger_position(text,bigint)")
    op.execute("DROP FUNCTION admin.trigger_position()")
    op.execute("DROP TABLE admin.trigger_dispatch")
    with maintenance():
        op.execute("DROP FUNCTION public.mantle_hook_identity(uuid)")
        op.execute("DROP FUNCTION public.mantle_due_triggers(timestamptz,integer)")
    op.execute("DROP TABLE public.trigger_fires")
    op.execute("ALTER TABLE public.tasks DROP CONSTRAINT tasks_trigger_owner_fk")
    op.execute("DROP INDEX public.tasks_owner_trigger_idx")
    # Preserve already created tasks, but remove references to discarded definitions.
    op.execute("GRANT UPDATE(trigger_id) ON public.tasks TO mantle_maintenance")
    with maintenance():
        op.execute("UPDATE public.tasks SET trigger_id=NULL WHERE trigger_id IS NOT NULL")
    op.execute("REVOKE UPDATE(trigger_id) ON public.tasks FROM mantle_maintenance")
    op.execute("DROP TABLE public.triggers")
