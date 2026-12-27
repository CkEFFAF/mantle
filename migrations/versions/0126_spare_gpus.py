"""Cards of a machine that every queue leaves to other people (m32 Q-04)."""

from alembic import op

revision = "0126"
down_revision = "0125"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.devices ADD COLUMN spare_gpus smallint NOT NULL DEFAULT 0
          CHECK (spare_gpus BETWEEN 0 AND 16);
        GRANT UPDATE (spare_gpus) ON public.devices TO mantle_app;
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE public.devices DROP COLUMN spare_gpus")
