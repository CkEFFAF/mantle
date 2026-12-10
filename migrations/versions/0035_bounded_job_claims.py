"""Bound the number of ready jobs ranked for each claim."""

from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE OR REPLACE FUNCTION admin.claim_jobs_for(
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
                  AND CASE WHEN p_kinds IS NULL THEN j.kind NOT IN (
                               'conversation.route', 'conversation.summarize'
                           )
                           ELSE j.kind = ANY(p_kinds) END
                  AND j.attempts = j.max_attempts AND j.locked_until <= p_now
                ORDER BY j.locked_until, j.id LIMIT p_limit FOR UPDATE SKIP LOCKED
            )
            UPDATE admin.jobs AS j SET locked_until = NULL, last_error_code = 'lease_expired'
            FROM expired WHERE expired.id = j.id;

            RETURN QUERY
            WITH candidates AS MATERIALIZED (
                SELECT j.id, j.owner_id, j.priority, j.run_after
                FROM admin.jobs AS j
                WHERE j.lane = p_lane AND j.completed_at IS NULL
                  AND CASE WHEN p_kinds IS NULL THEN j.kind NOT IN (
                               'conversation.route', 'conversation.summarize'
                           )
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
                ORDER BY j.run_after, j.priority DESC, j.id
                LIMIT 1000
            ), eligible AS (
                SELECT id, row_number() OVER (
                    PARTITION BY owner_id ORDER BY priority DESC, run_after, id
                ) AS owner_turn
                FROM candidates
            ), selected AS (
                SELECT j.id FROM admin.jobs AS j JOIN eligible AS e ON e.id = j.id
                -- Keep the row-locking scan on the candidate primary keys.
                WHERE j.id = ANY(ARRAY(SELECT id FROM candidates))
                  AND j.completed_at IS NULL AND j.attempts < j.max_attempts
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
    # The default worker skips specialized jobs without enumerating kinds in the queue.
    op.execute("""
        CREATE OR REPLACE FUNCTION admin.claim_jobs(text, integer, integer, timestamptz)
        RETURNS SETOF admin.jobs
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT * FROM admin.claim_jobs_for($1, $2, $3, $4, NULL::text[])
        $$
    """)


def downgrade() -> None:
    op.execute("""
        CREATE OR REPLACE FUNCTION admin.claim_jobs_for(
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
    op.execute("""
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
