"""Add folder grants for bot work on devices and the approvals that create them."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None

_CLASSES = "('files.read', 'files.write', 'shell', 'agent')"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE public.device_folder_grants (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          device_id uuid NOT NULL,
          root text NOT NULL CHECK (pg_catalog.char_length(root) BETWEEN 1 AND 1024),
          op_class text NOT NULL CHECK (op_class IN {_CLASSES}),
          bot_id uuid,
          uses_left integer CHECK (uses_left >= 0),
          created_at timestamptz NOT NULL,
          FOREIGN KEY (device_id, owner_kind, owner_id)
            REFERENCES public.devices (id, owner_kind, owner_id) ON DELETE CASCADE,
          FOREIGN KEY (bot_id, owner_kind, owner_id)
            REFERENCES public.bots (id, owner_kind, owner_id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        "CREATE INDEX device_folder_grants_owner_idx "
        "ON public.device_folder_grants (owner_id, device_id, op_class)"
    )
    enable_tenant_rls("device_folder_grants")
    protect_owner("device_folder_grants")

    op.execute(
        f"""
        CREATE TABLE public.approvals (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          device_id uuid NOT NULL,
          bot_id uuid NOT NULL,
          task_id uuid,
          run_id uuid,
          op text NOT NULL CHECK (op ~ '^[a-z][a-z0-9_-]*(\\.[a-z][a-z0-9_-]*)+$'),
          op_class text NOT NULL CHECK (op_class IN {_CLASSES}),
          path text NOT NULL CHECK (pg_catalog.char_length(path) BETWEEN 1 AND 1024),
          detail jsonb NOT NULL DEFAULT '{{}}'
            CHECK (pg_catalog.jsonb_typeof(detail) = 'object'
                   AND pg_catalog.octet_length(detail::text) <= 8192),
          status text NOT NULL DEFAULT 'pending'
            CHECK (status IN ('pending', 'approved', 'denied')),
          remember boolean NOT NULL DEFAULT false,
          message_id uuid,
          created_at timestamptz NOT NULL,
          decided_at timestamptz,
          CHECK ((status = 'pending') = (decided_at IS NULL)),
          UNIQUE (id, owner_kind, owner_id),
          FOREIGN KEY (device_id, owner_kind, owner_id)
            REFERENCES public.devices (id, owner_kind, owner_id) ON DELETE CASCADE,
          FOREIGN KEY (bot_id, owner_kind, owner_id)
            REFERENCES public.bots (id, owner_kind, owner_id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        "CREATE INDEX approvals_owner_status_idx ON public.approvals (owner_id, status, created_at)"
    )
    enable_tenant_rls("approvals")
    protect_owner("approvals")
    op.execute(
        """
        ALTER TABLE public.device_folder_grants ADD COLUMN approval_id uuid,
          ADD FOREIGN KEY (approval_id, owner_kind, owner_id)
            REFERENCES public.approvals (id, owner_kind, owner_id) ON DELETE CASCADE
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.device_folder_grants TO mantle_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.approvals TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.device_folder_grants")
    op.execute("DROP TABLE public.approvals")
