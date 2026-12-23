"""Structured run results: labelled arrays and tables (m32 §4.19)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0087"
down_revision = "0086"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.research_results (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          scope_id text NOT NULL CHECK (char_length(scope_id) BETWEEN 1 AND 1024),
          run_id uuid NOT NULL,
          key text NOT NULL CHECK (key ~ '^[A-Za-z0-9_][A-Za-z0-9_./@%:-]{0,159}$'),
          kind text NOT NULL CHECK (kind IN ('array', 'table')),
          at jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(at) = 'object' AND octet_length(at::text) <= 1024),
          step bigint CHECK (step IS NULL OR step >= 0),
          payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object' AND octet_length(payload::text) <= 4194304),
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, run_id)
            REFERENCES public.research_runs (owner_id, owner_kind, experiment_id) ON DELETE CASCADE
        );
        CREATE INDEX research_results_owner_run_key_idx ON public.research_results (owner_id, run_id, key, created_at);
        CREATE INDEX research_results_owner_scope_idx ON public.research_results (owner_id, scope_id, key);
    """)
    enable_tenant_rls("research_results")
    protect_owner("research_results")
    op.execute("GRANT SELECT, INSERT, DELETE ON public.research_results TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.research_results")
