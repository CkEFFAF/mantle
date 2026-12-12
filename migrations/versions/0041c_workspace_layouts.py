"""Personal workspace layouts for home, projects and bots."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0041c"
down_revision = "0041b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.layouts (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            scope_id text COLLATE "C" CHECK (scope_id <> ''),
            name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 60),
            name_key text COLLATE "C" NOT NULL,
            tree jsonb NOT NULL CHECK (jsonb_typeof(tree) = 'object'),
            is_default boolean NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version > 0),
            updated_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id, id),
            FOREIGN KEY (scope_id, owner_kind, owner_id)
                REFERENCES public.scopes (id, owner_kind, owner_id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX layouts_name ON public.layouts "
        "(owner_id, coalesce(scope_id,''), name_key)"
    )
    op.execute(
        "CREATE UNIQUE INDEX layouts_default ON public.layouts "
        "(owner_id, coalesce(scope_id,'')) WHERE is_default"
    )
    enable_tenant_rls("layouts")
    protect_owner("layouts")
    op.execute(
        "GRANT SELECT, INSERT, DELETE, UPDATE (name, name_key, tree, is_default, version, updated_at) "
        "ON public.layouts TO mantle_app"
    )


def downgrade() -> None:
    op.execute("DROP TABLE public.layouts")
