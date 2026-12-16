"""Pin a source library revision on a resumable transfer to an owned device."""

import sqlalchemy as sa
from alembic import op

from migrations.rls import maintenance

revision = "0050b"
down_revision = "0050a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A populated downgrade retains the additive columns under restrictive RLS.
    # Both policies and the columns live on 0049 tables, so rolling back past
    # 0049 also removes the compatibility state without any dangling references.
    if op.get_bind().scalar(
        sa.text("""
        SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_policy
            WHERE polrelid='public.transfers'::regclass AND polname='legacy_device_origins')
    """)
    ):
        op.execute("DROP POLICY legacy_device_receipts ON public.transfer_chunks")
        op.execute("DROP POLICY legacy_device_origins ON public.transfers")
        return
    op.execute("""
        ALTER TABLE public.transfers
          ALTER COLUMN source_device DROP NOT NULL,
          ADD COLUMN source_item uuid,
          ADD COLUMN source_version uuid,
          ADD CONSTRAINT transfer_origin CHECK ((
            (source_device IS NOT NULL AND source_item IS NULL AND source_version IS NULL
                AND source->>'device'=source_device::text)
            OR
            (source_device IS NULL AND source_item IS NOT NULL AND source_version IS NOT NULL
                AND NOT (source ? 'device') AND on_conflict IN ('fail','rename')
                AND source->>'item'=source_item::text
                AND source->>'version'=source_version::text)
          ) IS TRUE),
          ADD CONSTRAINT transfer_file_version
            FOREIGN KEY (owner_id,source_item,source_version)
            REFERENCES public.file_versions(owner_id,item_id,id) ON DELETE CASCADE
    """)
    op.execute("""
        CREATE INDEX transfers_library_source ON public.transfers(owner_id,source_item,source_version)
        WHERE source_item IS NOT NULL
    """)


def downgrade() -> None:
    op.execute("LOCK TABLE public.transfers, public.transfer_chunks IN ACCESS EXCLUSIVE MODE")
    with maintenance():
        has_rows = op.get_bind().scalar(
            sa.text("SELECT EXISTS(SELECT 1 FROM public.transfers WHERE source_device IS NULL)")
        )
    if has_rows:
        # Old applications assume source_device is present. Restrictive policies
        # combine with tenant isolation and deny reads, writes and receipt access
        # for library jobs even when the owner is the same. Backups retain both.
        op.execute("""
            CREATE POLICY legacy_device_origins ON public.transfers AS RESTRICTIVE
            FOR ALL TO mantle_app USING (source_device IS NOT NULL)
            WITH CHECK (source_device IS NOT NULL)
        """)
        op.execute("""
            CREATE POLICY legacy_device_receipts ON public.transfer_chunks AS RESTRICTIVE
            FOR ALL TO mantle_app USING (EXISTS (
                SELECT 1 FROM public.transfers t
                WHERE t.owner_id=transfer_chunks.owner_id AND t.id=transfer_chunks.transfer_id
                  AND t.source_device IS NOT NULL
            ))
        """)
        return
    op.execute("ALTER TABLE public.transfers ALTER COLUMN source_device SET NOT NULL")
    op.execute("""
        ALTER TABLE public.transfers
          DROP CONSTRAINT transfer_file_version,
          DROP CONSTRAINT transfer_origin,
          DROP COLUMN source_version,
          DROP COLUMN source_item
    """)
