"""Findings, claims, baselines and test-set evaluations (m32 §2.2, §2.4; R-07, R-03)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0068"
down_revision = "0067"
branch_labels = None
depends_on = None

_TABLES = ("research_findings", "research_claims", "research_test_evals", "research_baselines")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.research_findings (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          scope_id text NOT NULL CHECK (char_length(scope_id) <= 1024),
          code text NOT NULL CHECK (code ~ '^F-[0-9]{2,4}$'),
          kind text NOT NULL CHECK (kind IN ('phenomenon','result','problem','conclusion')),
          status text NOT NULL CHECK (status IN ('open','verified','resolved','rejected')),
          title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
          body text NOT NULL DEFAULT '' CHECK (char_length(body) <= 20000),
          created_by jsonb NOT NULL DEFAULT '{}',
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id)
        );
        CREATE UNIQUE INDEX research_findings_owner_code_idx ON public.research_findings (owner_id, scope_id, code);

        CREATE TABLE public.research_claims (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          scope_id text NOT NULL CHECK (char_length(scope_id) <= 1024),
          code text NOT NULL CHECK (code ~ '^C-[0-9]{2,4}$'),
          paper_kind text NOT NULL CHECK (paper_kind IN ('record','library')),
          paper_id text NOT NULL CHECK (char_length(paper_id) BETWEEN 1 AND 200),
          anchor text NOT NULL DEFAULT '' CHECK (char_length(anchor) <= 200),
          statement text NOT NULL CHECK (char_length(statement) BETWEEN 1 AND 1000),
          status text NOT NULL CHECK (status IN ('unverified','consistent','partial','inconsistent')),
          note text NOT NULL DEFAULT '' CHECK (char_length(note) <= 4000),
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id)
        );
        CREATE UNIQUE INDEX research_claims_owner_code_idx ON public.research_claims (owner_id, scope_id, code);

        CREATE TABLE public.research_test_evals (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          variant_id uuid NOT NULL,
          run_id uuid NOT NULL,
          checkpoint jsonb NOT NULL CHECK (jsonb_typeof(checkpoint) = 'object'),
          state text NOT NULL CHECK (state IN ('requested','approved','rejected','done')),
          split_hash text NOT NULL DEFAULT '' CHECK (char_length(split_hash) <= 100),
          metrics jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(metrics) = 'object'),
          requested_by jsonb NOT NULL DEFAULT '{}',
          decided_at timestamptz,
          executed_by jsonb NOT NULL DEFAULT '{}',
          executed_at timestamptz,
          superseded_by uuid,
          supersede_reason text NOT NULL DEFAULT '' CHECK (char_length(supersede_reason) <= 1000),
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, variant_id)
            REFERENCES public.research_variants (owner_id, owner_kind, id) ON DELETE CASCADE,
          FOREIGN KEY (run_id, owner_kind, owner_id)
            REFERENCES public.experiments (id, owner_kind, owner_id) ON DELETE RESTRICT
        );
        CREATE UNIQUE INDEX research_test_evals_owner_live_idx
          ON public.research_test_evals (owner_id, variant_id)
          WHERE superseded_by IS NULL AND state <> 'rejected';

        CREATE TABLE public.research_baselines (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          scope_id text NOT NULL CHECK (char_length(scope_id) <= 1024),
          code text NOT NULL CHECK (code ~ '^B-[0-9]{2,4}$'),
          method text NOT NULL CHECK (char_length(method) BETWEEN 1 AND 120),
          source text NOT NULL CHECK (source IN ('reported','reproduced')),
          split text NOT NULL DEFAULT '' CHECK (char_length(split) <= 120),
          eval_set text NOT NULL CHECK (eval_set IN ('val','test')),
          checkpoint_rule text NOT NULL CHECK (checkpoint_rule IN ('final','best_val','last','step')),
          step bigint,
          metrics jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(metrics) = 'object'),
          citation text NOT NULL DEFAULT '' CHECK (char_length(citation) <= 500),
          run_id uuid,
          test_eval_id uuid,
          registered_by jsonb NOT NULL DEFAULT '{}',
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          CHECK (source <> 'reported' OR char_length(citation) > 0),
          CHECK (source <> 'reproduced' OR run_id IS NOT NULL OR test_eval_id IS NOT NULL),
          FOREIGN KEY (run_id, owner_kind, owner_id)
            REFERENCES public.experiments (id, owner_kind, owner_id) ON DELETE RESTRICT,
          FOREIGN KEY (owner_id, owner_kind, test_eval_id)
            REFERENCES public.research_test_evals (owner_id, owner_kind, id) ON DELETE RESTRICT
        );
        CREATE UNIQUE INDEX research_baselines_owner_code_idx ON public.research_baselines (owner_id, scope_id, code);
    """)
    for table in _TABLES:
        enable_tenant_rls(table)
        protect_owner(table)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO mantle_app")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE public.{table}")
