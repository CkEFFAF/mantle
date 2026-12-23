"""A redone diagram waits beside the approved one it would replace (0009 LS-4-5)."""

from alembic import op

revision = "0109"
down_revision = "0108"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.learn_visuals ADD COLUMN replaces uuid,
            ADD CONSTRAINT learn_visuals_replaces_check
                CHECK (replaces IS NULL OR replaces <> id);
        CREATE INDEX learn_visuals_replaces_idx ON public.learn_visuals (owner_id, replaces)
            WHERE replaces IS NOT NULL;
    """)


def downgrade() -> None:
    # A pending new version stays as an ordinary candidate.
    op.execute("ALTER TABLE public.learn_visuals DROP COLUMN replaces")
