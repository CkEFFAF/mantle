"""Which GPUs a background command works on (0023)."""

from alembic import op

revision = "0119"
down_revision = "0118"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.background_commands
            ADD COLUMN gpus smallint[] NOT NULL DEFAULT '{}' CHECK (cardinality(gpus) <= 64),
            ADD COLUMN gpu_name text CHECK (char_length(gpu_name) BETWEEN 1 AND 120)
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE public.background_commands DROP COLUMN gpu_name, DROP COLUMN gpus")
