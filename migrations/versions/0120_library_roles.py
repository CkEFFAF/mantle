"""What each device that keeps library files is for (m24 §9)."""

from alembic import op

revision = "0120"
down_revision = "0119"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.library_hosts ADD COLUMN role text NOT NULL DEFAULT 'backup'
            CHECK (role IN ('main','backup'));
        CREATE UNIQUE INDEX library_hosts_main_idx
            ON public.library_hosts (owner_id) WHERE role='main';
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE public.library_hosts DROP COLUMN role")
