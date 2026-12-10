"""Read tenant settings once per memory query."""

from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Uncorrelated subqueries are evaluated once per statement, including when a
    # connection reuses a plan under another tenant. Preserve every branch of
    # mantle_can_read from 0001 and keep forced row-level security in place.
    op.execute("""
        ALTER POLICY tenant ON public.memory_items USING (
          (owner_kind = 'user' AND owner_id =
            (SELECT NULLIF(pg_catalog.current_setting('mantle.user_id', true), '')::uuid))
          OR (owner_kind = 'global' AND owner_id =
            '00000000-0000-0000-0000-000000000000'::uuid
            AND (SELECT pg_catalog.current_setting('mantle.user_id', true)) <> '')
          OR (owner_kind = 'group' AND owner_id = ANY (
            (SELECT NULLIF(pg_catalog.current_setting('mantle.group_ids', true), ''))::uuid[]
          ) AND (SELECT pg_catalog.current_setting('mantle.user_id', true)) <> '')
        )
    """)


def downgrade() -> None:
    op.execute("""
        ALTER POLICY tenant ON public.memory_items
        USING (public.mantle_can_read(owner_kind, owner_id))
    """)
