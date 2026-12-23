"""An agent may start one agent on another device within the same run attempt (0011 §4.2)."""

from alembic import op

from migrations.rls import maintenance

revision = "0106"
down_revision = "0105"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Still one session for each installed agent. An agent started this way gets no Mantle
    # tools, so it cannot start another.
    op.execute("""
        DROP INDEX public.agent_sessions_active;
        CREATE UNIQUE INDEX agent_sessions_active
            ON public.agent_sessions(owner_id,run_id,lease_epoch,install_id)
            WHERE status='running';
    """)


def downgrade() -> None:
    # The older version tracks one session for each run attempt; keep the one that began first.
    with maintenance():
        op.execute("""
            UPDATE public.agent_sessions s
            SET status='cancelled',finished_at=COALESCE(s.finished_at,clock_timestamp())
            WHERE s.status='running' AND EXISTS (
                SELECT FROM public.agent_sessions o
                WHERE o.owner_id=s.owner_id AND o.run_id=s.run_id
                  AND o.lease_epoch=s.lease_epoch AND o.status='running'
                  AND (o.started_at,o.id)<(s.started_at,s.id)
            )
        """)
    op.execute("""
        DROP INDEX public.agent_sessions_active;
        CREATE UNIQUE INDEX agent_sessions_active
            ON public.agent_sessions(owner_id,run_id,lease_epoch) WHERE status='running';
    """)
