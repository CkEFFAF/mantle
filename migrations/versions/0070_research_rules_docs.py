"""Stop rules, research documents and bot reading state (m32 §2.5; R-04, R-08)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0070"
down_revision = "0069"
branch_labels = None
depends_on = None

_TABLES = ("research_docs", "research_bot_reads", "research_stop_rules")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.research_docs (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          scope_id text NOT NULL CHECK (char_length(scope_id) <= 1024),
          entry_id uuid NOT NULL,
          code text NOT NULL CHECK (code ~ '^[DM]-[0-9]{2,4}$'),
          kind text NOT NULL CHECK (kind IN ('domain','manual')),
          bot_onboarding boolean NOT NULL DEFAULT false,
          priority integer NOT NULL DEFAULT 0,
          revision integer NOT NULL DEFAULT 1,
          summary text NOT NULL DEFAULT '' CHECK (char_length(summary) <= 1000),
          version integer NOT NULL DEFAULT 1,
          revised_at timestamptz NOT NULL,
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, entry_id) REFERENCES public.library_items (owner_id, id) ON DELETE CASCADE
        );
        CREATE UNIQUE INDEX research_docs_owner_code_idx ON public.research_docs (owner_id, scope_id, code);
        CREATE INDEX research_docs_owner_entry_idx ON public.research_docs (owner_id, entry_id);

        CREATE TABLE public.research_bot_reads (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          bot_id uuid NOT NULL,
          doc_id uuid NOT NULL,
          revision_read integer NOT NULL,
          read_at timestamptz NOT NULL,
          run_id uuid,
          PRIMARY KEY (owner_id, owner_kind, bot_id, doc_id),
          FOREIGN KEY (bot_id, owner_kind, owner_id) REFERENCES public.bots (id, owner_kind, owner_id) ON DELETE CASCADE,
          FOREIGN KEY (owner_id, owner_kind, doc_id) REFERENCES public.research_docs (owner_id, owner_kind, id) ON DELETE CASCADE
        );

        CREATE TABLE public.research_stop_rules (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          scope_id text NOT NULL CHECK (char_length(scope_id) <= 1024),
          code text NOT NULL CHECK (code ~ '^R[0-9]{1,4}$'),
          applies_to jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(applies_to) = 'object'),
          rule jsonb NOT NULL CHECK (jsonb_typeof(rule) = 'object' AND octet_length(rule::text) <= 4096),
          enabled boolean NOT NULL DEFAULT true,
          doc_id uuid,
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, doc_id)
            REFERENCES public.research_docs (owner_id, owner_kind, id) ON DELETE SET NULL (doc_id)
        );
        CREATE UNIQUE INDEX research_stop_rules_owner_code_idx ON public.research_stop_rules (owner_id, scope_id, code);
    """)
    for table in _TABLES:
        enable_tenant_rls(table)
        protect_owner(table)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO mantle_app")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE public.{table}")
