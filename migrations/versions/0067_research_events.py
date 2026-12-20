"""Experiment events and project error classes (m32 §2.7, R-15).

Not partitioned yet (more conservative); retention runs through ``purge`` (180 days).
"""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0067"
down_revision = "0066"
branch_labels = None
depends_on = None

_TABLES = ("research_events", "research_error_classes")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.research_events (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          scope_id text NOT NULL CHECK (char_length(scope_id) <= 1024),
          run_id uuid,
          queue_item_id uuid,
          device_id uuid,
          seq integer NOT NULL DEFAULT 0 CHECK (seq >= 0),
          kind text NOT NULL CHECK (char_length(kind) <= 40),
          source text NOT NULL CHECK (source IN ('sdk','supervisor','server')),
          sources text[] NOT NULL DEFAULT '{}',
          err_class text,
          fingerprint text CHECK (fingerprint IS NULL OR fingerprint ~ '^[0-9a-f]{12}$'),
          payload jsonb NOT NULL DEFAULT '{}'
            CHECK (jsonb_typeof(payload) = 'object' AND octet_length(payload::text) <= 16384),
          stderr_ref uuid,
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (run_id, owner_kind, owner_id)
            REFERENCES public.experiments (id, owner_kind, owner_id) ON DELETE CASCADE
        );
        CREATE INDEX research_events_owner_run_idx ON public.research_events (owner_id, run_id, seq);
        CREATE INDEX research_events_owner_fp_idx ON public.research_events (owner_id, scope_id, fingerprint);
        CREATE INDEX research_events_owner_time_idx ON public.research_events (owner_id, scope_id, created_at DESC);

        CREATE TABLE public.research_error_classes (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          scope_id text NOT NULL CHECK (char_length(scope_id) <= 1024),
          class text NOT NULL,
          pattern text NOT NULL CHECK (char_length(pattern) BETWEEN 1 AND 300),
          field text NOT NULL CHECK (field IN ('exc_type','message','stderr')),
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id)
        );
        CREATE INDEX research_error_classes_owner_scope_idx ON public.research_error_classes (owner_id, scope_id);
    """)
    for table in _TABLES:
        enable_tenant_rls(table)
        protect_owner(table)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO mantle_app")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE public.{table}")
