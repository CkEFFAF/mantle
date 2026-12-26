"""How long a run has worked, without the time it waited for an answer (0021 §3.1)."""

from alembic import op

revision = "0117"
down_revision = "0116"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.runs
            ADD COLUMN resumed_at timestamptz,
            ADD COLUMN worked interval NOT NULL DEFAULT '0'
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE public.runs DROP COLUMN worked, DROP COLUMN resumed_at")
