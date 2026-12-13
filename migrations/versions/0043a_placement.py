"""Bind an encrypted device plan and its current placement to the task owner."""

from alembic import op

revision = "0043a"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.devices ADD COLUMN job_features text[] NOT NULL DEFAULT '{}'
            CHECK (job_features <@ ARRAY['invoke.v1','jobs.v1','shell'] AND cardinality(job_features)<=3)
    """)
    op.execute("GRANT UPDATE (job_features) ON public.devices TO mantle_app")
    op.execute("""
        ALTER TABLE public.tasks ADD COLUMN device_job jsonb
          CHECK (device_job IS NULL OR (
            jsonb_typeof(device_job) = 'object'
            AND device_job ?& ARRAY['kid', 'sealed']
            AND octet_length(device_job::text) <= 81920
          ))
    """)
    op.execute("""
        ALTER TABLE public.runs ADD CONSTRAINT runs_device_owner_fk
          FOREIGN KEY (device_id, owner_kind, owner_id)
          REFERENCES public.devices(id, owner_kind, owner_id)
    """)
    op.execute("""
        CREATE INDEX runs_owner_device_idx ON public.runs (owner_id, device_id)
        WHERE device_id IS NOT NULL
    """)


def downgrade() -> None:
    # An earlier runtime could otherwise send a pending job to a model.
    op.execute("LOCK TABLE public.tasks IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        CREATE POLICY jobs_downgrade ON public.tasks FOR SELECT TO CURRENT_USER
          USING (device_job IS NOT NULL)
    """)
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM public.tasks WHERE device_job IS NOT NULL
                       AND status IN ('queued', 'running', 'paused', 'waiting')) THEN
                RAISE EXCEPTION 'Drain or cancel device jobs before downgrading 0043a';
            END IF;
        END $$
    """)
    op.execute("DROP POLICY jobs_downgrade ON public.tasks")
    op.execute("DROP INDEX public.runs_owner_device_idx")
    op.execute("ALTER TABLE public.runs DROP CONSTRAINT runs_device_owner_fk")
    op.execute("ALTER TABLE public.tasks DROP COLUMN device_job")
    op.execute("ALTER TABLE public.devices DROP COLUMN job_features")
