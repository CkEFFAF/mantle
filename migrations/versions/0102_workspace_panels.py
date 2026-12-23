"""Room in a workspace's settings for the panels its owner makes (m35 §4.1.2)."""

from alembic import op

from migrations.rls import maintenance

revision = "0102"
down_revision = "0101"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.workspaces DROP CONSTRAINT workspaces_settings_check;
        ALTER TABLE public.workspaces ADD CONSTRAINT workspaces_settings_check
          CHECK (jsonb_typeof(settings)='object' AND octet_length(settings::text)<=524288);
    """)


def downgrade() -> None:
    with maintenance():
        op.execute(
            "UPDATE public.workspaces SET settings=settings-'ui.panels' WHERE settings ? 'ui.panels'"
        )
    op.execute("""
        ALTER TABLE public.workspaces DROP CONSTRAINT workspaces_settings_check;
        ALTER TABLE public.workspaces ADD CONSTRAINT workspaces_settings_check
          CHECK (jsonb_typeof(settings)='object' AND octet_length(settings::text)<=16384);
    """)
