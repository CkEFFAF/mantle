"""Experiment queue and GPU status (m32 §2.3; R-05, R-06)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0069"
down_revision = "0068"
branch_labels = None
depends_on = None

_TABLES = ("research_queues", "research_queue_items", "device_gpu_status")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.research_queues (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          scope_id text NOT NULL CHECK (char_length(scope_id) <= 1024),
          revision bigint NOT NULL DEFAULT 0,
          backfill boolean NOT NULL DEFAULT false,
          allowed_devices uuid[] NOT NULL DEFAULT '{}' CHECK (cardinality(allowed_devices) <= 32),
          PRIMARY KEY (owner_id, owner_kind, scope_id)
        );

        CREATE TABLE public.research_queue_items (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          scope_id text NOT NULL CHECK (char_length(scope_id) <= 1024),
          variant_id uuid NOT NULL,
          rank integer NOT NULL DEFAULT 0,
          state text NOT NULL CHECK (state IN ('queued','dispatching','running','done','cancelled','failed_to_start')),
          command text NOT NULL CHECK (char_length(command) BETWEEN 1 AND 4000),
          workdir text NOT NULL CHECK (char_length(workdir) BETWEEN 1 AND 1024),
          resources jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(resources) = 'object'),
          env jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(env) = 'object'),
          submitted_by jsonb NOT NULL DEFAULT '{}',
          submitted_at timestamptz NOT NULL,
          device_id uuid,
          lease_until timestamptz,
          started_at timestamptz,
          ended_at timestamptz,
          run_id uuid,
          note text NOT NULL DEFAULT '' CHECK (char_length(note) <= 2000),
          version integer NOT NULL DEFAULT 1,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, variant_id)
            REFERENCES public.research_variants (owner_id, owner_kind, id) ON DELETE CASCADE,
          FOREIGN KEY (device_id, owner_kind, owner_id)
            REFERENCES public.devices (id, owner_kind, owner_id) ON DELETE SET NULL (device_id),
          FOREIGN KEY (run_id, owner_kind, owner_id)
            REFERENCES public.experiments (id, owner_kind, owner_id) ON DELETE SET NULL (run_id)
        );
        CREATE INDEX research_queue_items_owner_state_idx
          ON public.research_queue_items (owner_id, scope_id, state, rank);

        CREATE TABLE public.device_gpu_status (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          device_id uuid NOT NULL,
          gpu_index integer NOT NULL CHECK (gpu_index BETWEEN 0 AND 63),
          name text NOT NULL CHECK (char_length(name) <= 120),
          uuid text NOT NULL CHECK (char_length(uuid) <= 120),
          util_pct integer NOT NULL CHECK (util_pct BETWEEN 0 AND 100),
          mem_used_mb integer NOT NULL CHECK (mem_used_mb >= 0),
          mem_total_mb integer NOT NULL CHECK (mem_total_mb >= 0),
          temp_c integer,
          processes jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(processes) = 'array' AND jsonb_array_length(processes) <= 64),
          idle_samples integer NOT NULL DEFAULT 0,
          sampled_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, device_id, gpu_index),
          FOREIGN KEY (device_id, owner_kind, owner_id)
            REFERENCES public.devices (id, owner_kind, owner_id) ON DELETE CASCADE
        );
    """)
    for table in _TABLES:
        enable_tenant_rls(table)
        protect_owner(table)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO mantle_app")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE public.{table}")
