"""Add personal routing profiles: an ordered list of model bindings per profile."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.routing_profiles (
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          profile text NOT NULL CHECK (profile ~ '^[a-z][a-z0-9_-]{0,63}$'),
          bindings jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(bindings) = 'array'
            AND pg_catalog.jsonb_array_length(bindings) <= 32
            AND pg_catalog.octet_length(bindings::text) <= 16384),
          version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, profile)
        )
        """
    )
    enable_tenant_rls("routing_profiles")
    protect_owner("routing_profiles")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.routing_profiles TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.routing_profiles")
