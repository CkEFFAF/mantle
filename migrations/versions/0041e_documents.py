"""Versioned personal Yjs documents and the bounded update journal."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0041e"
down_revision = "0041d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.documents (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            library_item_id uuid NOT NULL CHECK (library_item_id=id),
            format text NOT NULL CHECK (format IN ('markdown','richtext')),
            ydoc_state bytea NOT NULL CHECK (octet_length(ydoc_state) BETWEEN 2 AND 393216),
            state_vector bytea NOT NULL CHECK (octet_length(state_vector) BETWEEN 1 AND 393216),
            seq bigint NOT NULL CHECK (seq>=0),
            compacted bigint NOT NULL CHECK (compacted BETWEEN 0 AND seq),
            snapshot_seq bigint NOT NULL CHECK (snapshot_seq BETWEEN 0 AND seq),
            snapshot_version_id uuid NOT NULL,
            updated_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,id),
            FOREIGN KEY (owner_id,library_item_id) REFERENCES public.library_items (owner_id,id)
                ON DELETE CASCADE,
            FOREIGN KEY (owner_id,library_item_id,snapshot_version_id)
                REFERENCES public.file_versions (owner_id,item_id,id) ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE public.document_updates (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            document_id uuid NOT NULL,
            seq bigint NOT NULL CHECK (seq>0),
            "update" bytea NOT NULL CHECK (octet_length("update") BETWEEN 2 AND 393216),
            author jsonb NOT NULL CHECK (jsonb_typeof(author)='object'),
            created_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,document_id,seq),
            FOREIGN KEY (owner_id,document_id) REFERENCES public.documents (owner_id,id)
                ON DELETE CASCADE
        )
    """)
    for table in ("documents", "document_updates"):
        enable_tenant_rls(table)
        protect_owner(table)
    op.execute("""
        GRANT SELECT, INSERT, UPDATE (ydoc_state,state_vector,seq,compacted,
            snapshot_seq,snapshot_version_id,updated_at) ON public.documents TO mantle_app
    """)
    op.execute("GRANT SELECT, INSERT, DELETE ON public.document_updates TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.document_updates")
    op.execute("DROP TABLE public.documents")
