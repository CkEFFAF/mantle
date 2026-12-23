"""Each reader's own formula recognition key (0013 §4.4). Only its sealed form is stored."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0103"
down_revision = "0102"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.paper_settings (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          formula_key jsonb CHECK (jsonb_typeof(formula_key) = 'object'
            AND octet_length(formula_key::text) <= 2048),
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind)
        );
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.paper_settings TO mantle_app;
    """)
    enable_tenant_rls("paper_settings")
    protect_owner("paper_settings")


def downgrade() -> None:
    op.execute("DROP TABLE public.paper_settings")
