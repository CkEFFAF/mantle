"""Find idle conversations and invalidate summaries of changed messages."""

from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None

_DUE = "due_conversation_summaries(timestamptz, integer)"
_REQUEUE = "clear_finished_summary_job(text, timestamptz, boolean)"


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.conversations ADD COLUMN summary_revision bigint NOT NULL DEFAULT 0;
        CREATE INDEX conversations_summary_idle_idx
          ON public.conversations (last_message_at, owner_id, id)
          WHERE archived_at IS NULL AND last_message_at IS NOT NULL;
        CREATE INDEX summaries_coverage_idx
          ON public.summaries (owner_id, conversation_id, upto_message_id DESC)
          WHERE thread_id IS NULL;
        GRANT DELETE ON public.summaries TO mantle_app;
        CREATE FUNCTION public.invalidate_conversation_summaries() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            UPDATE public.conversations SET summary_revision = summary_revision + 1
            WHERE id = NEW.conversation_id AND owner_id = NEW.owner_id;
            DELETE FROM public.summaries
            WHERE conversation_id = NEW.conversation_id AND owner_id = NEW.owner_id
              AND upto_message_id >= NEW.id;
            RETURN NEW;
        END
        $$;
        REVOKE ALL ON FUNCTION public.invalidate_conversation_summaries() FROM PUBLIC;
        CREATE TRIGGER messages_invalidate_summaries AFTER UPDATE OF text, status ON public.messages
        FOR EACH ROW WHEN (
            OLD.status = 'complete' AND (OLD.text IS DISTINCT FROM NEW.text OR NEW.status <> OLD.status)
        ) EXECUTE FUNCTION public.invalidate_conversation_summaries();
    """)
    op.execute("""
        CREATE FUNCTION admin.due_conversation_summaries(p_before timestamptz, p_limit integer)
        RETURNS TABLE (
            owner_id uuid, conversation_id uuid, revision bigint, after_id uuid, through_id uuid
        )
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT c.owner_id, c.id, c.summary_revision, previous.upto_message_id, boundary.id
            FROM public.conversations AS c
            CROSS JOIN LATERAL (
                SELECT m.id FROM public.messages AS m
                WHERE m.owner_id = c.owner_id AND m.conversation_id = c.id
                  AND m.status = 'complete' AND m.text <> ''
                  AND NOT EXISTS (
                      SELECT 1 FROM public.messages AS pending
                      WHERE pending.owner_id = c.owner_id AND pending.conversation_id = c.id
                        AND pending.status = 'streaming' AND pending.id <= m.id
                  )
                ORDER BY m.id DESC LIMIT 1
            ) AS boundary
            LEFT JOIN LATERAL (
                SELECT s.upto_message_id FROM public.summaries AS s
                WHERE s.owner_id = c.owner_id AND s.conversation_id = c.id AND s.thread_id IS NULL
                ORDER BY s.upto_message_id DESC LIMIT 1
            ) AS previous ON true
            WHERE c.archived_at IS NULL AND c.last_message_at <= p_before
              AND (previous.upto_message_id IS NULL OR previous.upto_message_id < boundary.id)
              AND NOT EXISTS (
                  SELECT 1 FROM admin.jobs AS j
                  WHERE j.idempotency_key = 'conversation.summarize:' || c.id::text || ':' ||
                    c.summary_revision::text || ':' ||
                    COALESCE(previous.upto_message_id::text, 'start') || ':' || boundary.id::text
                    AND j.completed_at IS NULL
              )
            ORDER BY c.last_message_at, c.id LIMIT LEAST(GREATEST(p_limit, 1), 100)
        $$;
        GRANT SELECT ON public.conversations, public.messages, public.summaries, admin.jobs
          TO mantle_maintenance;
        GRANT CREATE ON SCHEMA admin TO mantle_maintenance;
    """)
    op.execute(f"ALTER FUNCTION admin.{_DUE} OWNER TO mantle_maintenance")
    op.execute(f"REVOKE ALL ON FUNCTION admin.{_DUE} FROM PUBLIC, mantle_app")
    op.execute(f"GRANT EXECUTE ON FUNCTION admin.{_DUE} TO mantle_app")
    op.execute("REVOKE CREATE ON SCHEMA admin FROM mantle_maintenance")
    op.execute("""
        CREATE FUNCTION admin.clear_finished_summary_job(
            p_key text, p_now timestamptz, p_manual boolean
        ) RETURNS void
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            DELETE FROM admin.jobs
            WHERE idempotency_key = p_key AND kind = 'conversation.summarize'
              AND owner_id = NULLIF(current_setting('mantle.user_id', true), '')::uuid
              AND (completed_at IS NOT NULL OR (
                  p_manual AND payload->>'kind' = 'manual' AND attempts = max_attempts
                  AND (locked_until IS NULL OR locked_until <= p_now)
              ))
        $$;
        CREATE OR REPLACE FUNCTION admin.claim_jobs(text, integer, integer, timestamptz)
        RETURNS SETOF admin.jobs
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT * FROM admin.claim_jobs_for($1, $2, $3, $4, ARRAY(
              SELECT DISTINCT kind FROM admin.jobs
              WHERE lane = $1 AND completed_at IS NULL
                AND kind NOT IN ('conversation.route', 'conversation.summarize')
            ))
        $$
    """)
    op.execute(f"REVOKE ALL ON FUNCTION admin.{_REQUEUE} FROM PUBLIC, mantle_app")
    op.execute(f"GRANT EXECUTE ON FUNCTION admin.{_REQUEUE} TO mantle_app")


def downgrade() -> None:
    op.execute("""
        CREATE OR REPLACE FUNCTION admin.claim_jobs(text, integer, integer, timestamptz)
        RETURNS SETOF admin.jobs
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT * FROM admin.claim_jobs_for($1, $2, $3, $4, NULL::text[])
        $$
    """)
    op.execute(f"DROP FUNCTION admin.{_DUE}")
    op.execute(f"DROP FUNCTION admin.{_REQUEUE}")
    op.execute("""
        REVOKE SELECT ON public.conversations, public.messages, public.summaries, admin.jobs
          FROM mantle_maintenance;
        DROP TRIGGER messages_invalidate_summaries ON public.messages;
        DROP FUNCTION public.invalidate_conversation_summaries();
        REVOKE DELETE ON public.summaries FROM mantle_app;
        DROP INDEX public.summaries_coverage_idx;
        DROP INDEX public.conversations_summary_idle_idx;
        ALTER TABLE public.conversations DROP COLUMN summary_revision;
    """)
