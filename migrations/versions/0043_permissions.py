"""Bind policy reviews to the existing tenant-owned approval ledger."""

from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.approvals
          ALTER COLUMN device_id DROP NOT NULL,
          DROP CONSTRAINT approvals_op_class_check,
          DROP CONSTRAINT approvals_status_check,
          ADD COLUMN action jsonb CHECK (jsonb_typeof(action) = 'object'),
          ADD COLUMN summary text CHECK (length(summary) <= 2000),
          ADD COLUMN estimate jsonb CHECK (jsonb_typeof(estimate) = 'object'),
          ADD COLUMN tainted_by jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(tainted_by) = 'array'),
          ADD COLUMN expires_at timestamptz,
          ADD COLUMN decided_via text CHECK (decided_via IN ('ui','reply','rule','channel')),
          ADD COLUMN consumed_at timestamptz,
          ADD COLUMN invocation jsonb CHECK (invocation IS NULL OR (
            jsonb_typeof(invocation) = 'object' AND action IS NOT NULL
            AND invocation ?& ARRAY['kid','sealed']
            AND octet_length(invocation::text) <= 1048576)),
          ADD COLUMN review_run_id uuid GENERATED ALWAYS AS
              (CASE WHEN action IS NOT NULL THEN run_id END) STORED,
          ADD CONSTRAINT approvals_policy_run_fk FOREIGN KEY (review_run_id, owner_kind, owner_id)
              REFERENCES public.runs (id, owner_kind, owner_id) ON DELETE CASCADE,
          ADD CONSTRAINT approvals_policy_class CHECK (
            (op_class IN ('files.read','files.write','shell','agent') AND device_id IS NOT NULL)
            OR (op_class = 'permission' AND device_id IS NULL AND action IS NOT NULL)),
          ADD CONSTRAINT approvals_policy_status CHECK (
            status IN ('pending','approved','denied','expired','cancelled')),
          ADD CONSTRAINT approvals_policy_shape CHECK (
            action IS NULL OR (task_id IS NOT NULL AND run_id IS NOT NULL
              AND summary IS NOT NULL AND expires_at IS NOT NULL AND expires_at > created_at))
    """)
    op.execute("""
        CREATE INDEX approvals_owner_run_idx ON public.approvals
          (owner_id, run_id, status) WHERE action IS NOT NULL
    """)


def downgrade() -> None:
    # Policy reviews have no representation in F-01. Never turn them into
    # folder grants. Cascade also retires any remaining single-use grants.
    op.execute("LOCK TABLE public.approvals IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        CREATE POLICY approvals_downgrade ON public.approvals
        TO CURRENT_USER USING (action IS NOT NULL)
    """)
    op.execute("""
        CREATE POLICY approvals_downgrade_runs ON public.runs
        FOR SELECT TO CURRENT_USER USING (status IN ('waiting', 'running'))
    """)
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (
                SELECT 1 FROM public.approvals a JOIN public.runs r ON r.id = a.run_id
                WHERE a.action IS NOT NULL AND r.status IN ('waiting', 'running')
            ) THEN
                RAISE EXCEPTION 'Drain or cancel active policy reviews before downgrading 0043';
            END IF;
        END $$
    """)
    op.execute("DROP POLICY approvals_downgrade_runs ON public.runs")
    op.execute("DELETE FROM public.approvals WHERE action IS NOT NULL")
    op.execute("DROP POLICY approvals_downgrade ON public.approvals")
    op.execute("DROP INDEX public.approvals_owner_run_idx")
    op.execute("""
        ALTER TABLE public.approvals
          DROP CONSTRAINT approvals_policy_run_fk,
          DROP COLUMN review_run_id,
          DROP CONSTRAINT approvals_policy_shape,
          DROP CONSTRAINT approvals_policy_status,
          DROP CONSTRAINT approvals_policy_class,
          DROP COLUMN invocation, DROP COLUMN action, DROP COLUMN summary, DROP COLUMN estimate, DROP COLUMN tainted_by,
          DROP COLUMN expires_at, DROP COLUMN decided_via, DROP COLUMN consumed_at,
          ALTER COLUMN device_id SET NOT NULL,
          ADD CONSTRAINT approvals_op_class_check CHECK (
            op_class IN ('files.read','files.write','shell','agent')),
          ADD CONSTRAINT approvals_status_check CHECK (status IN ('pending','approved','denied'))
    """)
