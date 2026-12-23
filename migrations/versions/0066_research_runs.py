"""Run extensions in a side table (m32 §2.2, R-02)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0066"
down_revision = "0065"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.research_runs (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          experiment_id uuid NOT NULL,
          variant_id uuid,
          queue_item_id uuid,
          launched_by jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(launched_by) = 'object'),
          snapshot jsonb NOT NULL DEFAULT '{}'
            CHECK (jsonb_typeof(snapshot) = 'object' AND octet_length(snapshot::text) <= 262144),
          end_reason text CHECK (end_reason IN ('finished','failed','crashed','stopped_by_user','stopped_by_rule','stopped_by_bot')),
          end_note text NOT NULL DEFAULT '' CHECK (char_length(end_note) <= 2000),
          outcome text CHECK (outcome IN ('poor','invalid')),
          outcome_note text NOT NULL DEFAULT '' CHECK (char_length(outcome_note) <= 2000),
          stop_rule_id uuid,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, experiment_id),
          FOREIGN KEY (experiment_id, owner_kind, owner_id)
            REFERENCES public.experiments (id, owner_kind, owner_id) ON DELETE CASCADE,
          FOREIGN KEY (owner_id, owner_kind, variant_id)
            REFERENCES public.research_variants (owner_id, owner_kind, id) ON DELETE SET NULL (variant_id)
        );
        CREATE INDEX research_runs_owner_variant_idx ON public.research_runs (owner_id, variant_id);
    """)
    enable_tenant_rls("research_runs")
    protect_owner("research_runs")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.research_runs TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.research_runs")
