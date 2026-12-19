"""Store manually scoped personal memories outside ordinary recall."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.protected_memory_items (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          category text NOT NULL CHECK (category IN (
            'health', 'financial', 'identity', 'location', 'third_party', 'other'
          )),
          envelope jsonb NOT NULL CHECK (
            jsonb_typeof(envelope) = 'object'
            AND envelope ?& ARRAY['kid', 'sealed']
            AND jsonb_typeof(envelope->'kid') = 'string'
            AND jsonb_typeof(envelope->'sealed') = 'string'
            AND (envelope->>'kid') COLLATE "C" ~ '^[a-f0-9]{8}$'
            AND octet_length(envelope->>'sealed') BETWEEN 40 AND 28000
          ),
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id)
        );
        CREATE INDEX protected_memory_items_owner_created_idx
          ON public.protected_memory_items (owner_id, created_at DESC, id DESC);
    """)
    enable_tenant_rls("protected_memory_items")
    protect_owner("protected_memory_items")
    op.execute("GRANT SELECT, INSERT, DELETE ON public.protected_memory_items TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.protected_memory_items")
