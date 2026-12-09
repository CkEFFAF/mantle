"""Add the system job queue and maintain the UTC event partitions."""

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

_FUNCTIONS = (
    "enqueue(text, text, uuid, jsonb, integer, timestamptz, integer, text, timestamptz)",
    "claim_jobs(text, integer, integer, timestamptz)",
    "complete_job(bigint, integer, timestamptz)",
    "fail_job(bigint, integer, text, timestamptz, timestamptz)",
    "job_health(timestamptz)",
    "maintain_event_partitions(timestamptz)",
    "purge_completed_jobs(timestamptz)",
)


def upgrade() -> None:
    op.execute("""
        CREATE TABLE admin.jobs (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            lane text NOT NULL CHECK (lane IN ('interactive', 'background')),
            kind text NOT NULL CHECK (kind ~ '^[a-z][a-z0-9_.-]{0,63}$'),
            owner_id uuid,
            payload jsonb NOT NULL DEFAULT '{}' CHECK (
                jsonb_typeof(payload) = 'object' AND pg_column_size(payload) <= 4096
            ),
            priority integer NOT NULL DEFAULT 0,
            run_after timestamptz NOT NULL,
            attempts integer NOT NULL DEFAULT 0,
            max_attempts integer NOT NULL DEFAULT 10 CHECK (max_attempts BETWEEN 1 AND 32),
            idempotency_key text NOT NULL UNIQUE CHECK (length(idempotency_key) BETWEEN 1 AND 200),
            locked_until timestamptz,
            last_error_code text CHECK (last_error_code ~ '^[a-z][a-z0-9_]{0,63}$'),
            created_at timestamptz NOT NULL,
            completed_at timestamptz,
            CHECK (attempts BETWEEN 0 AND max_attempts)
        );
        CREATE INDEX jobs_claim_idx ON admin.jobs (lane, run_after, priority DESC, id)
            WHERE completed_at IS NULL AND attempts < max_attempts;
        CREATE INDEX jobs_final_lease_idx ON admin.jobs (locked_until)
            WHERE completed_at IS NULL AND attempts = max_attempts AND locked_until IS NOT NULL;
        CREATE INDEX jobs_completed_idx ON admin.jobs (completed_at)
            WHERE completed_at IS NOT NULL;
        REVOKE ALL ON TABLE admin.jobs FROM PUBLIC, mantle_app;
        GRANT SELECT ON TABLE admin.jobs TO mantle_backup;
    """)
    op.execute("""
        CREATE FUNCTION admin.enqueue(
            p_lane text, p_kind text, p_owner uuid, p_payload jsonb, p_priority integer,
            p_run_after timestamptz, p_max_attempts integer, p_key text, p_now timestamptz
        ) RETURNS bigint
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            INSERT INTO admin.jobs AS j
                (lane, kind, owner_id, payload, priority, run_after, max_attempts,
                 idempotency_key, created_at)
            VALUES (p_lane, p_kind, p_owner, p_payload, p_priority, p_run_after,
                    p_max_attempts, p_key, p_now)
            ON CONFLICT (idempotency_key) DO UPDATE SET idempotency_key = EXCLUDED.idempotency_key
            RETURNING j.id
        $$
    """)
    op.execute("""
        CREATE FUNCTION admin.claim_jobs(
            p_lane text, p_limit integer, p_lease_seconds integer, p_now timestamptz
        ) RETURNS SETOF admin.jobs
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF p_lane NOT IN ('interactive', 'background') OR p_lane IS NULL
               OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 100
               OR p_lease_seconds IS NULL OR p_lease_seconds NOT BETWEEN 1 AND 3600
               OR p_now IS NULL THEN
                RAISE EXCEPTION 'Invalid job claim' USING ERRCODE = 'invalid_parameter_value';
            END IF;

            WITH expired AS (
                SELECT j.id FROM admin.jobs AS j
                WHERE j.lane = p_lane AND j.completed_at IS NULL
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
                WHERE j.lane = p_lane AND j.completed_at IS NULL AND j.attempts < j.max_attempts
                  AND j.run_after <= p_now AND (j.locked_until IS NULL OR j.locked_until <= p_now)
            ), selected AS (
                SELECT j.id FROM admin.jobs AS j JOIN eligible AS e ON e.id = j.id
                WHERE j.lane = p_lane AND j.completed_at IS NULL AND j.attempts < j.max_attempts
                  AND j.run_after <= p_now AND (j.locked_until IS NULL OR j.locked_until <= p_now)
                ORDER BY e.owner_turn, j.priority DESC, j.run_after, j.id
                LIMIT p_limit FOR UPDATE OF j SKIP LOCKED
            )
            UPDATE admin.jobs AS j
            SET attempts = j.attempts + 1,
                last_error_code = CASE WHEN j.locked_until IS NOT NULL THEN 'lease_expired'
                                       ELSE j.last_error_code END,
                locked_until = p_now + make_interval(secs => p_lease_seconds)
            FROM selected WHERE selected.id = j.id
            RETURNING j.*;
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION admin.complete_job(p_job bigint, p_attempt integer, p_now timestamptz)
        RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            WITH updated AS (
                UPDATE admin.jobs SET completed_at = p_now, locked_until = NULL,
                    last_error_code = NULL
                WHERE id = p_job AND attempts = p_attempt AND locked_until > p_now
                  AND completed_at IS NULL RETURNING id
            )
            SELECT EXISTS (SELECT FROM updated)
        $$
    """)
    op.execute("""
        CREATE FUNCTION admin.fail_job(
            p_job bigint, p_attempt integer, p_code text, p_retry_at timestamptz, p_now timestamptz
        ) RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            WITH updated AS (
                UPDATE admin.jobs SET locked_until = NULL, last_error_code = p_code,
                    run_after = GREATEST(p_retry_at, p_now)
                WHERE id = p_job AND attempts = p_attempt AND locked_until > p_now
                  AND completed_at IS NULL RETURNING id
            )
            SELECT EXISTS (SELECT FROM updated)
        $$
    """)
    op.execute("""
        CREATE FUNCTION admin.job_health(p_now timestamptz)
        RETURNS TABLE (queued bigint, running bigint, dead_letters bigint)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT count(*) FILTER (
                       WHERE (locked_until IS NULL OR locked_until <= p_now)
                         AND attempts < max_attempts
                   ),
                   count(*) FILTER (WHERE locked_until > p_now),
                   count(*) FILTER (
                       WHERE (locked_until IS NULL OR locked_until <= p_now)
                         AND attempts = max_attempts
                   )
            FROM admin.jobs WHERE completed_at IS NULL
        $$
    """)
    op.execute("""
        CREATE FUNCTION admin.purge_completed_jobs(p_now timestamptz)
        RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            DELETE FROM admin.jobs WHERE completed_at < p_now - interval '7 days'
        $$
    """)
    op.execute("""
        CREATE FUNCTION admin.maintain_event_partitions(p_now timestamptz)
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE
            month_start timestamp;
            next_month timestamp;
            partition_name text;
        BEGIN
            IF p_now IS NULL OR p_now < statement_timestamp() - interval '2 days'
               OR p_now > statement_timestamp() + interval '2 days' THEN
                RAISE EXCEPTION 'Invalid partition date' USING ERRCODE = 'invalid_parameter_value';
            END IF;
            PERFORM pg_advisory_xact_lock(473241, 2);
            month_start := date_trunc('month', p_now AT TIME ZONE 'UTC');
            FOR month_offset IN 0..2 LOOP
                next_month := month_start + interval '1 month';
                partition_name := 'events_' || to_char(month_start, 'YYYY_MM');
                IF NOT EXISTS (
                    SELECT FROM pg_inherits
                    WHERE inhparent = 'public.events'::regclass
                      AND inhrelid = to_regclass(format('public.%I', partition_name))
                ) THEN
                    EXECUTE format(
                        'CREATE TABLE public.%I PARTITION OF public.events '
                        'FOR VALUES FROM (%L) TO (%L)',
                        partition_name, month_start AT TIME ZONE 'UTC', next_month AT TIME ZONE 'UTC'
                    );
                    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', partition_name);
                    EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY', partition_name);
                    EXECUTE format(
                        'CREATE POLICY tenant ON public.%I FOR SELECT TO mantle_app '
                        'USING (public.mantle_can_read(owner_kind, owner_id))', partition_name
                    );
                    EXECUTE format(
                        'REVOKE ALL ON TABLE public.%I FROM PUBLIC, mantle_app', partition_name
                    );
                END IF;
                month_start := next_month;
            END LOOP;
        END
        $$
    """)
    for signature in _FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION admin.{signature} FROM PUBLIC, mantle_app")
        op.execute(f"GRANT EXECUTE ON FUNCTION admin.{signature} TO mantle_app")


def downgrade() -> None:
    for signature in reversed(_FUNCTIONS):
        op.execute(f"DROP FUNCTION admin.{signature}")
    op.execute("DROP TABLE admin.jobs")
