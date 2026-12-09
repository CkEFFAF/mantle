"""Add references with snapshots and pinned references per scope."""

from alembic import op

from migrations.rls import allow_group_writes, enable_tenant_rls, protect_owner

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.refs (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          scope_id text COLLATE "C" NOT NULL,
          kind text NOT NULL CHECK (kind IN ('record', 'memory', 'scope', 'url')),
          target_id text NOT NULL CHECK (pg_catalog.char_length(target_id) BETWEEN 1 AND 2048),
          snapshot jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(snapshot) = 'object'),
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL,
          CONSTRAINT refs_owner_key UNIQUE (id, owner_kind, owner_id),
          CONSTRAINT refs_scope_fkey FOREIGN KEY (scope_id, owner_kind, owner_id)
            REFERENCES public.scopes (id, owner_kind, owner_id)
        )
        """
    )
    op.execute("CREATE INDEX refs_owner_target_idx ON public.refs (owner_id, kind, target_id)")
    op.execute("CREATE INDEX refs_owner_scope_idx ON public.refs (owner_id, scope_id, created_at)")
    enable_tenant_rls("refs")
    allow_group_writes("refs")
    protect_owner("refs")
    op.execute(
        """
        CREATE TABLE public.pins (
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          scope_id text COLLATE "C" NOT NULL,
          ref_id uuid NOT NULL,
          position integer NOT NULL CHECK (position BETWEEN 0 AND 999),
          pinned_by uuid NOT NULL,
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, scope_id, ref_id),
          CONSTRAINT pins_scope_fkey FOREIGN KEY (scope_id, owner_kind, owner_id)
            REFERENCES public.scopes (id, owner_kind, owner_id) ON DELETE CASCADE,
          CONSTRAINT pins_ref_fkey FOREIGN KEY (ref_id, owner_kind, owner_id)
            REFERENCES public.refs (id, owner_kind, owner_id) ON DELETE CASCADE
        )
        """
    )
    enable_tenant_rls("pins")
    allow_group_writes("pins")
    protect_owner("pins")
    op.execute("GRANT SELECT, INSERT, DELETE ON public.refs TO mantle_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.pins TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.pins")
    op.execute("DROP TABLE public.refs")
