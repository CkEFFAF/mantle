"""Durable transfer state and verified chunk receipts."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.transfers (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL, id uuid NOT NULL,
            source jsonb NOT NULL, dest jsonb NOT NULL,
            source_device uuid NOT NULL, dest_device uuid NOT NULL,
            size bigint CHECK(size>=0), chunk_size int NOT NULL CHECK(chunk_size>0),
            content_hash text CHECK(content_hash ~ '^[0-9a-f]{64}$'),
            manifest_sha256 text CHECK(manifest_sha256 ~ '^[0-9a-f]{64}$'),
            status text NOT NULL CHECK(status IN ('running','paused','verifying','done','failed','cancelled')),
            route text NOT NULL CHECK(route IN ('direct_lan','via_server','via_relay')),
            on_conflict text NOT NULL CHECK(on_conflict IN ('fail','overwrite','rename')),
            run_id uuid, error_code text CHECK(length(error_code)<=64),
            bytes_done bigint NOT NULL CHECK(bytes_done>=0 AND (size IS NULL OR bytes_done<=size)),
            revision bigint NOT NULL CHECK(revision>=0),created_at timestamptz NOT NULL,updated_at timestamptz NOT NULL,
            PRIMARY KEY(owner_id,id),
            CHECK(jsonb_typeof(source)='object' AND source ? 'path' AND source->>'device'=source_device::text),
            CHECK(jsonb_typeof(dest)='object' AND dest ? 'path' AND dest->>'device'=dest_device::text),
            FOREIGN KEY(source_device,owner_kind,owner_id) REFERENCES public.devices(id,owner_kind,owner_id) ON DELETE CASCADE,
            FOREIGN KEY(dest_device,owner_kind,owner_id) REFERENCES public.devices(id,owner_kind,owner_id) ON DELETE CASCADE,
            FOREIGN KEY(run_id,owner_kind,owner_id) REFERENCES public.runs(id,owner_kind,owner_id)
        )
    """)
    op.execute("CREATE INDEX transfers_recent ON public.transfers(owner_id,created_at DESC,id)")
    op.execute("""
        CREATE TABLE public.transfer_chunks (
            owner_kind public.owner_kind NOT NULL CHECK(owner_kind='user'),
            owner_id uuid NOT NULL,transfer_id uuid NOT NULL,
            chunk_index int NOT NULL CHECK(chunk_index>=0),
            sha256 text NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'),
            verified_at timestamptz NOT NULL,
            PRIMARY KEY(owner_id,transfer_id,chunk_index),
            FOREIGN KEY(owner_id,transfer_id) REFERENCES public.transfers(owner_id,id) ON DELETE CASCADE
        )
    """)
    enable_tenant_rls("transfers")
    protect_owner("transfers")
    enable_tenant_rls("transfer_chunks")
    protect_owner("transfer_chunks")
    op.execute("GRANT SELECT,INSERT,UPDATE ON public.transfers TO mantle_app")
    op.execute("GRANT SELECT,INSERT,DELETE ON public.transfer_chunks TO mantle_app")
    op.execute("GRANT SELECT ON public.transfers,public.transfer_chunks TO mantle_backup")


def downgrade() -> None:
    op.execute("DROP TABLE public.transfer_chunks")
    op.execute("DROP TABLE public.transfers")
