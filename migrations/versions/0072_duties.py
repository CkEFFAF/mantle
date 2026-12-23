"""Conversation-free bot duties. Keep their queue separate from chat supervision."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0072"
down_revision = "0071"
branch_labels = None
depends_on = None

# Same owner, privileges and query as 0030, except for the queue predicate.
_SUPERVISION_0030 = """
        GRANT CREATE ON SCHEMA admin TO mantle_maintenance;
        SET LOCAL ROLE mantle_maintenance;
        CREATE OR REPLACE FUNCTION admin.supervision_queued_bots(p_user_limit integer, p_limit integer)
        RETURNS TABLE (owner_id uuid, bot_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT eligible.owner_id, eligible.bot_id
            FROM (
                SELECT DISTINCT ON (due.owner_id) due.*
                FROM (
                    SELECT DISTINCT ON (t.owner_id, t.bot_id)
                        t.owner_id, t.bot_id, t.priority, t.created_at, t.id
                    FROM public.tasks AS t WHERE t.status = 'queued'
                    ORDER BY t.owner_id, t.bot_id, t.priority DESC, t.created_at, t.id
                ) AS due
                JOIN public.bots AS b ON b.owner_id = due.owner_id AND b.id = due.bot_id
                WHERE b.status = 'active'
                  AND (SELECT count(*) FROM public.runs AS r
                       WHERE r.owner_id = due.owner_id AND r.status IN ('running', 'waiting')) < p_user_limit
                  AND (SELECT count(*) FROM public.runs AS r
                       WHERE r.owner_id = due.owner_id AND r.bot_id = due.bot_id
                         AND r.status IN ('running', 'waiting')) < b.max_concurrent_runs
                ORDER BY due.owner_id, due.priority DESC, due.created_at, due.id
            ) AS eligible
            ORDER BY eligible.priority DESC, eligible.created_at, eligible.id
            LIMIT LEAST(GREATEST(p_limit, 1), 100)
        $$;
        RESET ROLE;
        REVOKE CREATE ON SCHEMA admin FROM mantle_maintenance;
"""
_SUPERVISION = _SUPERVISION_0030.replace(
    "WHERE t.status = 'queued'", "WHERE t.status = 'queued' AND t.kind = 'regular'"
)


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.bot_duties (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          duty text NOT NULL CHECK (duty ~ '^[a-z][a-z0-9_.-]{0,95}$'),
          bot_id uuid NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, duty),
          FOREIGN KEY (bot_id, owner_kind, owner_id)
            REFERENCES public.bots (id, owner_kind, owner_id) ON DELETE CASCADE
        );
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.bot_duties TO mantle_app;
        ALTER TABLE public.tasks
          ADD COLUMN kind text NOT NULL DEFAULT 'regular' CHECK (kind IN ('regular','duty')),
          ADD COLUMN duty text CHECK (duty ~ '^[a-z][a-z0-9_.-]{0,95}$'),
          ADD COLUMN subject jsonb CHECK (jsonb_typeof(subject)='object'),
          ADD COLUMN input jsonb CHECK (jsonb_typeof(input)='object'),
          ADD COLUMN output jsonb CHECK (jsonb_typeof(output)='object'),
          ADD COLUMN duty_feedback jsonb CHECK (jsonb_typeof(duty_feedback)='object'),
          ADD COLUMN duty_lease_id uuid,
          ADD COLUMN duty_lease_until timestamptz,
          ADD COLUMN duty_attempt integer NOT NULL DEFAULT 0 CHECK (duty_attempt>=0),
          ADD CONSTRAINT tasks_duty_shape CHECK (
            (kind='regular' AND duty IS NULL AND subject IS NULL AND input IS NULL
               AND output IS NULL AND duty_feedback IS NULL AND duty_lease_id IS NULL
               AND duty_lease_until IS NULL AND duty_attempt=0)
            OR
            (kind='duty' AND duty IS NOT NULL AND subject IS NOT NULL AND input IS NOT NULL
              AND conversation_id IS NULL AND parent_id IS NULL AND device_job IS NULL
              AND trigger_id IS NULL AND workflow_run_id IS NULL AND status <> 'paused'
              AND (waiting_on IS NULL OR waiting_on='device')
              AND (status='running') = (duty_lease_id IS NOT NULL)
              AND (status='running') = (duty_lease_until IS NOT NULL)
              AND (status='done') = (output IS NOT NULL)
              AND (status='done' OR duty_feedback IS NULL))
          );
        CREATE INDEX tasks_open_duties_idx ON public.tasks(owner_id,duty,bot_id)
          WHERE kind='duty' AND status IN ('queued','running','waiting');
    """)
    enable_tenant_rls("bot_duties")
    protect_owner("bot_duties")
    op.execute(_SUPERVISION)


def downgrade() -> None:
    # Never let an old supervisor process a live duty as a conversation.
    op.execute("""
        LOCK TABLE public.tasks IN ACCESS EXCLUSIVE MODE;
        CREATE POLICY duties_downgrade ON public.tasks FOR SELECT TO CURRENT_USER
          USING (kind='duty');
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM public.tasks WHERE kind='duty'
                     AND status IN ('queued','running','waiting')) THEN
            RAISE EXCEPTION 'Drain duty tasks before downgrading 0072';
          END IF;
        END $$;
        DROP POLICY duties_downgrade ON public.tasks;
    """)
    op.execute(_SUPERVISION_0030)
    op.execute("""
        DROP INDEX public.tasks_open_duties_idx;
        ALTER TABLE public.tasks DROP CONSTRAINT tasks_duty_shape,
          DROP COLUMN kind, DROP COLUMN duty, DROP COLUMN subject,
          DROP COLUMN input, DROP COLUMN output, DROP COLUMN duty_feedback,
          DROP COLUMN duty_lease_id, DROP COLUMN duty_lease_until, DROP COLUMN duty_attempt;
        DROP TABLE public.bot_duties;
    """)
