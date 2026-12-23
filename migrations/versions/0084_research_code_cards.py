"""Codebase cards: datasets, model architecture, entry points of a project repo (m32 §4.17)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0084"
down_revision = "0083"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.research_code_cards (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          repo_id uuid NOT NULL,
          commit text NOT NULL DEFAULT '' CHECK (char_length(commit) <= 64),
          card jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(card) = 'object' AND octet_length(card::text) <= 262144),
          excerpts jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(excerpts) = 'object' AND octet_length(excerpts::text) <= 524288),
          summary text NOT NULL DEFAULT '' CHECK (char_length(summary) <= 8000),
          summary_by jsonb NOT NULL DEFAULT '{}',
          scanned_at timestamptz,
          version integer NOT NULL DEFAULT 1,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, repo_id),
          FOREIGN KEY (owner_id, owner_kind, repo_id)
            REFERENCES public.research_repos (owner_id, owner_kind, id) ON DELETE CASCADE
        );
    """)
    enable_tenant_rls("research_code_cards")
    protect_owner("research_code_cards")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.research_code_cards TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.research_code_cards")
