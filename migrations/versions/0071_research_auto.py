"""Automatic handling rules, firings, stop requests and queue holds (m32 §2.7; R-17)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0071"
down_revision = "0070"
branch_labels = None
depends_on = None

_TABLES = ("research_auto_rules", "research_auto_firings", "research_stop_requests")


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.research_queues ADD COLUMN held boolean NOT NULL DEFAULT false;
        ALTER TABLE public.research_queues ADD COLUMN held_reason text NOT NULL DEFAULT ''
          CHECK (char_length(held_reason) <= 500);

        CREATE TABLE public.research_auto_rules (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          scope_id text NOT NULL CHECK (char_length(scope_id) <= 1024),
          name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
          template text CHECK (template IS NULL OR char_length(template) <= 40),
          trigger jsonb NOT NULL CHECK (jsonb_typeof(trigger) = 'object'),
          actions jsonb NOT NULL CHECK (jsonb_typeof(actions) = 'array' AND octet_length(actions::text) <= 8192),
          cooldown_s integer NOT NULL DEFAULT 0,
          max_per_day integer NOT NULL DEFAULT 50,
          enabled boolean NOT NULL DEFAULT true,
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id)
        );
        CREATE INDEX research_auto_rules_owner_scope_idx ON public.research_auto_rules (owner_id, scope_id);

        CREATE TABLE public.research_auto_firings (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          rule_id uuid NOT NULL,
          event_id uuid NOT NULL,
          dedupe_key text NOT NULL CHECK (char_length(dedupe_key) <= 300),
          outcome text NOT NULL CHECK (outcome IN ('done','skipped_cooldown','skipped_limit','needs_approval','failed','dry_run')),
          actions jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(actions) = 'array'),
          run_id uuid,
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, rule_id)
            REFERENCES public.research_auto_rules (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE UNIQUE INDEX research_auto_firings_owner_dedupe_idx ON public.research_auto_firings (owner_id, dedupe_key);
        CREATE INDEX research_auto_firings_owner_rule_idx ON public.research_auto_firings (owner_id, rule_id, created_at DESC);
        CREATE INDEX research_auto_firings_owner_run_idx ON public.research_auto_firings (owner_id, run_id);

        CREATE TABLE public.research_stop_requests (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          scope_id text NOT NULL CHECK (char_length(scope_id) <= 1024),
          run_id uuid,
          queue_item_id uuid,
          device_id uuid,
          reason text NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 1000),
          requested_by jsonb NOT NULL DEFAULT '{}',
          state text NOT NULL CHECK (state IN ('requested','approved','rejected','delivered')),
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          CHECK (run_id IS NOT NULL OR queue_item_id IS NOT NULL),
          FOREIGN KEY (run_id, owner_kind, owner_id)
            REFERENCES public.experiments (id, owner_kind, owner_id) ON DELETE CASCADE,
          FOREIGN KEY (owner_id, owner_kind, queue_item_id)
            REFERENCES public.research_queue_items (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE INDEX research_stop_requests_owner_state_idx ON public.research_stop_requests (owner_id, state, device_id);
    """)
    for table in _TABLES:
        enable_tenant_rls(table)
        protect_owner(table)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO mantle_app")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE public.{table}")
    op.execute("ALTER TABLE public.research_queues DROP COLUMN held_reason")
    op.execute("ALTER TABLE public.research_queues DROP COLUMN held")
