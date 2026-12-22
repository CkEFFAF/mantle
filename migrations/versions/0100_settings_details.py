"""Event choice per channel, bot speaking style and account notes."""

from alembic import op

revision = "0100"
down_revision = "0099"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.notification_channels ADD COLUMN kinds text[]
          CHECK (kinds IS NULL OR cardinality(kinds) BETWEEN 1 AND 32);
        COMMENT ON COLUMN public.notification_channels.kinds IS 'NULL sends every kind';
        ALTER TABLE public.bots ADD COLUMN style text NOT NULL DEFAULT ''
          CHECK (char_length(style) <= 500);
        ALTER TABLE public.provider_accounts ADD COLUMN note text NOT NULL DEFAULT ''
          CHECK (char_length(note) <= 500);
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE public.provider_accounts DROP COLUMN note;
        ALTER TABLE public.bots DROP COLUMN style;
        ALTER TABLE public.notification_channels DROP COLUMN kinds;
    """)
