"""Persist routing claims and partition the job consumers by kind."""

from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None

_CLAIM = "claim_jobs_for(text, integer, integer, timestamptz, text[])"
_LEGACY_CLAIM = "claim_jobs(text, integer, integer, timestamptz)"
_OLD_CLAIM = "claim_jobs_unfiltered(text, integer, integer, timestamptz)"
_DUE = "supervision_due_runs(timestamptz, integer)"
_QUEUED = "supervision_queued_bots(integer, integer)"


def upgrade() -> None:
    op.execute("ALTER TABLE public.messages ADD COLUMN routed_at timestamptz")
    op.execute("""
        CREATE INDEX jobs_supervision_order_idx
        ON admin.jobs (owner_id, (payload->>'conversation_id'), id)
        WHERE kind = 'conversation.route' AND completed_at IS NULL
    """)
    op.execute("""
        CREATE FUNCTION admin.claim_jobs_for(
            p_lane text, p_limit integer, p_lease_seconds integer,
            p_now timestamptz, p_kinds text[]
        ) RETURNS SETOF admin.jobs
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF p_lane IS NULL OR p_lane NOT IN ('interactive', 'background')
               OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 100
               OR p_lease_seconds IS NULL OR p_lease_seconds NOT BETWEEN 1 AND 3600
               OR p_now IS NULL THEN
                RAISE EXCEPTION 'Invalid job claim' USING ERRCODE = 'invalid_parameter_value';
            END IF;

            WITH expired AS (
                SELECT j.id FROM admin.jobs AS j
                WHERE j.lane = p_lane AND j.completed_at IS NULL
                  AND CASE WHEN p_kinds IS NULL THEN j.kind <> 'conversation.route'
                           ELSE j.kind = ANY(p_kinds) END
                  AND j.attempts = j.max_attempts AND j.locked_until <= p_now
                ORDER BY j.locked_until, j.id LIMIT p_limit FOR UPDATE SKIP LOCKED
            )
            UPDATE admin.jobs AS j SET locked_until = NULL, last_error_code = 'lease_expired'
            FROM expired WHERE expired.id = j.id;

            RETURN QUERY
            WITH eligible AS MATERIALIZED (
                SELECT j.id, row_number() OVER (
                    PARTITION BY j.owner_id ORDER BY j.priority DESC, j.run_after, j.id
                ) AS owner_turn
                FROM admin.jobs AS j
                WHERE j.lane = p_lane AND j.completed_at IS NULL
                  AND CASE WHEN p_kinds IS NULL THEN j.kind <> 'conversation.route'
                           ELSE j.kind = ANY(p_kinds) END
                  AND j.attempts < j.max_attempts AND j.run_after <= p_now
                  AND (j.locked_until IS NULL OR j.locked_until <= p_now)
                  AND (j.kind <> 'conversation.route' OR NOT EXISTS (
                      SELECT FROM admin.jobs AS prior
                      WHERE prior.kind = 'conversation.route' AND prior.owner_id = j.owner_id
                        AND prior.payload->>'conversation_id' = j.payload->>'conversation_id'
                        AND prior.id < j.id AND prior.completed_at IS NULL
                        AND (prior.attempts < prior.max_attempts OR prior.locked_until > p_now)
                  ))
            ), selected AS (
                SELECT j.id FROM admin.jobs AS j JOIN eligible AS e ON e.id = j.id
                WHERE j.completed_at IS NULL AND j.attempts < j.max_attempts
                  AND j.run_after <= p_now AND (j.locked_until IS NULL OR j.locked_until <= p_now)
                ORDER BY e.owner_turn, j.priority DESC, j.run_after, j.id
                LIMIT p_limit FOR UPDATE OF j SKIP LOCKED
            )
            UPDATE admin.jobs AS j SET attempts = j.attempts + 1,
                last_error_code = CASE WHEN j.locked_until IS NOT NULL THEN 'lease_expired'
                                       ELSE j.last_error_code END,
                locked_until = p_now + make_interval(secs => p_lease_seconds)
            FROM selected WHERE selected.id = j.id
            RETURNING j.*;
        END
        $$
    """)
    op.execute(f"REVOKE ALL ON FUNCTION admin.{_CLAIM} FROM PUBLIC, mantle_app")
    op.execute(f"GRANT EXECUTE ON FUNCTION admin.{_CLAIM} TO mantle_app")
    # A maintenance worker running the 0029 release must leave routing jobs alone.
    op.execute(f"ALTER FUNCTION admin.{_LEGACY_CLAIM} RENAME TO claim_jobs_unfiltered")
    op.execute(f"REVOKE ALL ON FUNCTION admin.{_OLD_CLAIM} FROM mantle_app")
    op.execute("""
        CREATE FUNCTION admin.claim_jobs(text, integer, integer, timestamptz)
        RETURNS SETOF admin.jobs
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT * FROM admin.claim_jobs_for($1, $2, $3, $4, NULL::text[])
        $$
    """)
    op.execute(f"REVOKE ALL ON FUNCTION admin.{_LEGACY_CLAIM} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION admin.{_LEGACY_CLAIM} TO mantle_app")
    op.execute("""
        CREATE INDEX runs_supervision_due_idx ON public.runs
          (lease_expires_at NULLS FIRST, started_at, id) WHERE status = 'running';
        CREATE FUNCTION admin.supervision_due_runs(p_now timestamptz, p_limit integer)
        RETURNS TABLE (owner_id uuid, run_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT r.owner_id, r.id FROM public.runs AS r
            WHERE r.status = 'running' AND (r.lease_expires_at IS NULL OR r.lease_expires_at <= p_now)
            ORDER BY r.lease_expires_at NULLS FIRST, r.started_at, r.id
            LIMIT LEAST(GREATEST(p_limit, 1), 100)
        $$;
        CREATE FUNCTION admin.supervision_queued_bots(p_user_limit integer, p_limit integer)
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
        GRANT SELECT ON public.runs, public.tasks, public.bots TO mantle_maintenance;
        GRANT USAGE, CREATE ON SCHEMA admin TO mantle_maintenance;
    """)
    for signature in (_DUE, _QUEUED):
        op.execute(f"ALTER FUNCTION admin.{signature} OWNER TO mantle_maintenance")
        op.execute(f"REVOKE ALL ON FUNCTION admin.{signature} FROM PUBLIC, mantle_app")
        op.execute(f"GRANT EXECUTE ON FUNCTION admin.{signature} TO mantle_app")
    op.execute("REVOKE CREATE ON SCHEMA admin FROM mantle_maintenance")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION admin.{_QUEUED}")
    op.execute(f"DROP FUNCTION admin.{_DUE}")
    op.execute("REVOKE SELECT ON public.runs, public.tasks, public.bots FROM mantle_maintenance")
    op.execute("DROP INDEX public.runs_supervision_due_idx")
    op.execute(f"DROP FUNCTION admin.{_LEGACY_CLAIM}")
    op.execute(f"ALTER FUNCTION admin.{_OLD_CLAIM} RENAME TO claim_jobs")
    op.execute(f"GRANT EXECUTE ON FUNCTION admin.{_LEGACY_CLAIM} TO mantle_app")
    op.execute(f"DROP FUNCTION admin.{_CLAIM}")
    op.execute("DROP INDEX admin.jobs_supervision_order_idx")
    op.execute("ALTER TABLE public.messages DROP COLUMN routed_at")
