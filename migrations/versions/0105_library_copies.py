"""Keep library files on the owner's devices, with the server as a cache (m24 §9)."""

from alembic import op

from migrations.rls import enable_tenant_rls, maintenance, protect_owner

revision = "0105"
down_revision = "0104"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.blobs
            ADD COLUMN cached boolean NOT NULL DEFAULT true,
            ADD COLUMN used_at timestamptz,
            ADD COLUMN wanted_at timestamptz;
        CREATE INDEX blobs_wanted_idx ON public.blobs (owner_id,wanted_at)
            WHERE wanted_at IS NOT NULL;
        GRANT UPDATE (cached,used_at,wanted_at) ON public.blobs TO mantle_app;

        CREATE TABLE public.library_storage (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL PRIMARY KEY,
            copies smallint NOT NULL CHECK (copies BETWEEN 1 AND 3),
            cache_bytes bigint NOT NULL CHECK (cache_bytes>=0),
            updated_at timestamptz NOT NULL
        );
        CREATE TABLE public.library_hosts (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            device_id uuid NOT NULL,
            folder text NOT NULL CHECK (char_length(folder) BETWEEN 1 AND 1024),
            max_bytes bigint NOT NULL CHECK (max_bytes>0),
            error text,
            PRIMARY KEY (owner_id,device_id),
            FOREIGN KEY (device_id,owner_kind,owner_id)
                REFERENCES public.devices(id,owner_kind,owner_id) ON DELETE CASCADE
        );
        -- No reference to blobs: a copy outlives its blob until the device has removed it.
        CREATE TABLE public.blob_copies (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            sha256 text COLLATE "C" NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
            device_id uuid NOT NULL,
            path text NOT NULL CHECK (char_length(path) BETWEEN 1 AND 2048),
            file_version text NOT NULL,
            size bigint NOT NULL CHECK (size>=0),
            created_at timestamptz NOT NULL,
            checked_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,sha256,device_id),
            FOREIGN KEY (device_id,owner_kind,owner_id)
                REFERENCES public.devices(id,owner_kind,owner_id) ON DELETE CASCADE
        );
        CREATE INDEX blob_copies_device_idx
            ON public.blob_copies (owner_id,device_id,checked_at);
    """)
    for table in ("library_storage", "library_hosts", "blob_copies"):
        enable_tenant_rls(table)
        protect_owner(table)
        op.execute(f"GRANT SELECT,INSERT,UPDATE,DELETE ON public.{table} TO mantle_app")
    # Boards can be removed from the workspace.
    op.execute("GRANT DELETE ON public.research_boards TO mantle_app")


def downgrade() -> None:
    # The older version only knows files on the server. Refuse to forget the only copies.
    with maintenance():
        op.execute("""
            DO $$ BEGIN
                IF EXISTS (SELECT FROM public.blobs WHERE NOT cached AND refcount>0) THEN
                    RAISE EXCEPTION
                        'Some library files are only on devices. Stop using devices for the library and wait until every file is back on the server.';
                END IF;
            END $$
        """)
    op.execute("""
        REVOKE DELETE ON public.research_boards FROM mantle_app;
        DROP TABLE public.blob_copies;
        DROP TABLE public.library_hosts;
        DROP TABLE public.library_storage;
        DROP INDEX public.blobs_wanted_idx;
        ALTER TABLE public.blobs
            DROP COLUMN cached, DROP COLUMN used_at, DROP COLUMN wanted_at;
    """)
