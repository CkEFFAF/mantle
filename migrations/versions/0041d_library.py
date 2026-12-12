"""Personal file versions, upload manifests and owner-local object keys."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0041d"
down_revision = "0041c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.blobs (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            sha256 text COLLATE "C" NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
            size bigint NOT NULL CHECK (size>=0),
            media_type text NOT NULL,
            storage_key text NOT NULL,
            encrypted boolean NOT NULL DEFAULT false,
            kid text,
            refcount bigint NOT NULL DEFAULT 0 CHECK (refcount>=0),
            created_at timestamptz NOT NULL,
            zero_since timestamptz,
            extracted_text text,
            preview text,
            PRIMARY KEY (owner_id,sha256),
            CHECK ((refcount=0) = (zero_since IS NOT NULL))
        )
    """)
    op.execute("""
        CREATE TABLE public.library_items (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            scope_id text COLLATE "C" NOT NULL,
            parent_id uuid CHECK (parent_id<>id),
            name text COLLATE "C" NOT NULL CHECK (octet_length(name) BETWEEN 1 AND 255),
            kind text NOT NULL CHECK (kind IN ('folder','link','file')),
            url text,
            current_version_id uuid,
            tags text[] NOT NULL,
            trust text NOT NULL CHECK (trust IN ('trusted','internal','untrusted')),
            provenance jsonb NOT NULL,
            version integer NOT NULL CHECK (version>0),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            deleted_at timestamptz,
            trash_root uuid,
            CHECK ((kind='file')=(current_version_id IS NOT NULL)),
            CHECK ((kind='link')=(url IS NOT NULL)),
            CHECK ((deleted_at IS NULL)=(trash_root IS NULL)),
            PRIMARY KEY (owner_id,id),
            UNIQUE (owner_id,scope_id,id),
            FOREIGN KEY (scope_id,owner_kind,owner_id)
                REFERENCES public.scopes (id,owner_kind,owner_id),
            FOREIGN KEY (owner_id,scope_id,parent_id)
                REFERENCES public.library_items (owner_id,scope_id,id)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX library_sibling_name ON public.library_items
            (owner_id,scope_id,parent_id,name) NULLS NOT DISTINCT WHERE deleted_at IS NULL
    """)
    op.execute("""
        CREATE INDEX library_listing ON public.library_items (owner_id,scope_id,parent_id,id)
    """)
    op.execute("""
        CREATE INDEX library_trash ON public.library_items (owner_id,deleted_at)
            WHERE deleted_at IS NOT NULL
    """)
    op.execute("""
        CREATE TABLE public.file_versions (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            item_id uuid NOT NULL,
            id uuid NOT NULL,
            blob_sha256 text COLLATE "C" NOT NULL,
            author jsonb NOT NULL,
            message text NOT NULL,
            created_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,item_id,id),
            FOREIGN KEY (owner_id,item_id)
                REFERENCES public.library_items (owner_id,id) ON DELETE CASCADE,
            FOREIGN KEY (owner_id,blob_sha256) REFERENCES public.blobs (owner_id,sha256)
        )
    """)
    op.execute("""
        ALTER TABLE public.library_items ADD CONSTRAINT library_current_version
            FOREIGN KEY (owner_id,id,current_version_id)
            REFERENCES public.file_versions (owner_id,item_id,id) DEFERRABLE INITIALLY DEFERRED
    """)
    op.execute("""
        CREATE TABLE public.upload_sessions (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            scope_id text COLLATE "C" NOT NULL,
            parent_id uuid,
            item_id uuid,
            expected_version integer,
            name text NOT NULL,
            size bigint NOT NULL CHECK (size>=0),
            part_size integer NOT NULL CHECK (part_size=8388608),
            received jsonb NOT NULL CHECK (jsonb_typeof(received)='object'),
            expected_sha256 text CHECK (expected_sha256 ~ '^[0-9a-f]{64}$'),
            prepared_sha256 text CHECK (prepared_sha256 ~ '^[0-9a-f]{64}$'),
            completed_id uuid,
            expires_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,id),
            FOREIGN KEY (scope_id,owner_kind,owner_id)
                REFERENCES public.scopes (id,owner_kind,owner_id),
            FOREIGN KEY (owner_id,scope_id,parent_id)
                REFERENCES public.library_items (owner_id,scope_id,id),
            FOREIGN KEY (owner_id,scope_id,item_id)
                REFERENCES public.library_items (owner_id,scope_id,id),
            FOREIGN KEY (owner_id,scope_id,completed_id)
                REFERENCES public.library_items (owner_id,scope_id,id),
            CHECK ((item_id IS NULL)=(expected_version IS NULL))
        )
    """)
    op.execute("CREATE INDEX library_expiry ON public.upload_sessions(owner_id,expires_at)")
    for table in ("blobs", "library_items", "file_versions", "upload_sessions"):
        enable_tenant_rls(table)
        protect_owner(table)
    op.execute(
        "GRANT SELECT, INSERT, DELETE, UPDATE (zero_since,refcount,extracted_text,preview) ON public.blobs TO mantle_app"
    )
    op.execute(
        "GRANT SELECT, INSERT, DELETE, UPDATE (parent_id,name,tags,version,updated_at,deleted_at,trash_root,current_version_id) ON public.library_items TO mantle_app"
    )
    op.execute("GRANT SELECT, INSERT ON public.file_versions TO mantle_app")
    op.execute(
        "GRANT SELECT, INSERT, DELETE, UPDATE (received,prepared_sha256,completed_id,expires_at) ON public.upload_sessions TO mantle_app"
    )


def downgrade() -> None:
    op.execute("DROP TABLE public.upload_sessions")
    op.execute("ALTER TABLE public.library_items DROP CONSTRAINT library_current_version")
    op.execute("DROP TABLE public.file_versions")
    op.execute("DROP TABLE public.library_items")
    op.execute("DROP TABLE public.blobs")
