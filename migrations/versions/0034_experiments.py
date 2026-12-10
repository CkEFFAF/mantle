"""Add experiments and their metric series, written by the Python SDK."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.experiments (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          project text NOT NULL CHECK (project ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$'),
          name text NOT NULL CHECK (pg_catalog.char_length(name) BETWEEN 1 AND 200),
          status text NOT NULL DEFAULT 'running'
            CHECK (status IN ('running', 'finished', 'failed', 'crashed')),
          config jsonb NOT NULL DEFAULT '{}'
            CHECK (pg_catalog.jsonb_typeof(config) = 'object'
                   AND pg_catalog.octet_length(config::text) <= 65536),
          summary jsonb NOT NULL DEFAULT '{}'
            CHECK (pg_catalog.jsonb_typeof(summary) = 'object'
                   AND pg_catalog.octet_length(summary::text) <= 65536),
          tags text[] NOT NULL DEFAULT '{}' CHECK (pg_catalog.cardinality(tags) <= 20),
          notes text NOT NULL DEFAULT '' CHECK (pg_catalog.char_length(notes) <= 10000),
          host text CHECK (pg_catalog.char_length(host) <= 255),
          device_id uuid,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          last_seen_at timestamptz NOT NULL,
          finished_at timestamptz,
          CHECK ((status = 'running') = (finished_at IS NULL)),
          UNIQUE (id, owner_kind, owner_id),
          FOREIGN KEY (device_id, owner_kind, owner_id)
            REFERENCES public.devices (id, owner_kind, owner_id) ON DELETE SET NULL (device_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX experiments_owner_project_idx "
        "ON public.experiments (owner_id, project, created_at DESC, id DESC)"
    )
    enable_tenant_rls("experiments")
    protect_owner("experiments")

    op.execute(
        """
        CREATE TABLE public.experiment_metrics (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          experiment_id uuid NOT NULL,
          key text NOT NULL CHECK (key ~ '^[A-Za-z0-9_][A-Za-z0-9_./-]{0,127}$'),
          step bigint NOT NULL CHECK (step >= 0),
          value double precision NOT NULL
            CHECK (value <> 'NaN'::double precision
                   AND value <> 'Infinity'::double precision
                   AND value <> '-Infinity'::double precision),
          at timestamptz NOT NULL,
          PRIMARY KEY (experiment_id, key, step),
          FOREIGN KEY (experiment_id, owner_kind, owner_id)
            REFERENCES public.experiments (id, owner_kind, owner_id) ON DELETE CASCADE
        )
        """
    )
    enable_tenant_rls("experiment_metrics")
    protect_owner("experiment_metrics")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.experiments TO mantle_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.experiment_metrics TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.experiment_metrics")
    op.execute("DROP TABLE public.experiments")
