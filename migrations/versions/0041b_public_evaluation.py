"""Permit only completed weekly public aggregates behind a live evaluation lease."""

from alembic import op

revision = "0041b"
down_revision = "0041a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE POLICY weekly_public_score ON public.eval_runs FOR INSERT TO mantle_owner
        WITH CHECK (SESSION_USER='mantle_app' AND owner_kind='global'
            AND owner_id='00000000-0000-0000-0000-000000000000'::uuid AND suite='longmemeval');
        CREATE UNIQUE INDEX eval_runs_public_week ON public.eval_runs (owner_id,(config->>'week'))
            WHERE owner_kind='global' AND suite='longmemeval';

        CREATE FUNCTION admin.record_longmemeval(
            p_job bigint, p_attempt integer, p_id uuid, p_week date, p_start timestamptz,
            p_end timestamptz, p_recall integer, p_previous integer, p_hits integer, p_all integer
        ) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE
            slot text := to_char(p_week,'YYYY-MM-DD');
        BEGIN
            IF (extract(isodow FROM p_week)=1 AND p_end>=p_start
                AND p_start >= (p_week + time '03:00') AT TIME ZONE 'UTC'
                AND p_hits BETWEEN 0 AND 120 AND p_all BETWEEN 0 AND p_hits
                AND p_recall::bigint*120 BETWEEN p_all::bigint*1000000-60 AND p_hits::bigint*1000000+60
                AND p_previous BETWEEN 0 AND 1000000 AND p_recall BETWEEN 0 AND 1000000)
                IS NOT TRUE THEN RETURN false; END IF;
            PERFORM FROM admin.jobs j WHERE j.id=p_job AND j.attempts=p_attempt AND j.kind='eval.run'
                AND j.owner_id IS NULL AND j.lane='background' AND j.completed_at IS NULL
                AND j.payload=jsonb_build_object('week',slot)
                AND j.idempotency_key='eval:public:'||slot
                AND j.run_after<=p_start AND j.locked_until>greatest(p_end,statement_timestamp()) FOR UPDATE;
            IF NOT FOUND THEN RETURN false; END IF;
            INSERT INTO public.eval_runs
                (owner_kind,owner_id,id,suite,config,metrics,started_at,ended_at)
            VALUES ('global','00000000-0000-0000-0000-000000000000',p_id,'longmemeval',
                jsonb_build_object('protocol','longmemeval-s-120-v1','week',slot,'previous_ppm',p_previous),
                jsonb_build_object('questions',120,'recall_ppm',p_recall,'hit_at_5',p_hits,
                    'all_at_5',p_all,'passed',p_recall>=p_previous-20000),p_start,p_end)
            ON CONFLICT DO NOTHING;
            RETURN true;
        END $$;
        REVOKE ALL ON FUNCTION admin.record_longmemeval(
            bigint,integer,uuid,date,timestamptz,timestamptz,integer,integer,integer,integer) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION admin.record_longmemeval(
            bigint,integer,uuid,date,timestamptz,timestamptz,integer,integer,integer,integer) TO mantle_app;
    """)


def downgrade() -> None:
    op.execute("""
        DELETE FROM admin.jobs WHERE owner_id IS NULL AND kind='eval.run' AND payload ? 'week'
          AND idempotency_key='eval:public:'||(payload->>'week');
        DROP FUNCTION admin.record_longmemeval(
            bigint,integer,uuid,date,timestamptz,timestamptz,integer,integer,integer,integer);
        DROP INDEX public.eval_runs_public_week;
        DROP POLICY weekly_public_score ON public.eval_runs;
    """)
