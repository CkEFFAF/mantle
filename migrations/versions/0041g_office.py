"""Tenant-owned WOPI editing state and version-specific PDF previews."""

from alembic import op

from migrations.rls import enable_tenant_rls, maintenance, protect_owner

revision = "0041g"
down_revision = "0041f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.office_locks (
            owner_kind public.owner_kind NOT NULL CHECK(owner_kind='user'),
            owner_id uuid NOT NULL,
            item_id uuid NOT NULL,
            value text NOT NULL CHECK(octet_length(value) BETWEEN 1 AND 1024),
            until timestamptz NOT NULL,
            PRIMARY KEY(owner_id,item_id),
            FOREIGN KEY(owner_id,item_id) REFERENCES public.library_items(owner_id,id) ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE public.office_handles (
            owner_kind public.owner_kind NOT NULL CHECK(owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            item_id uuid NOT NULL,
            version_id uuid NOT NULL,
            expires_at timestamptz NOT NULL,
            PRIMARY KEY(owner_id,id),
            FOREIGN KEY(owner_id,item_id,version_id)
              REFERENCES public.file_versions(owner_id,item_id,id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX office_handle_expiry ON public.office_handles(owner_id,expires_at)")
    op.execute("""
        CREATE TABLE public.office_previews (
            owner_kind public.owner_kind NOT NULL CHECK(owner_kind='user'),
            owner_id uuid NOT NULL,
            item_id uuid NOT NULL,
            version_id uuid NOT NULL,
            attempt uuid NOT NULL,
            state text NOT NULL CHECK(state IN ('pending','ready','failed')),
            updated_at timestamptz NOT NULL,
            pdf_sha text COLLATE "C",
            PRIMARY KEY(owner_id,item_id,version_id),
            FOREIGN KEY(owner_id,item_id,version_id)
              REFERENCES public.file_versions(owner_id,item_id,id) ON DELETE CASCADE,
            FOREIGN KEY(owner_id,pdf_sha) REFERENCES public.blobs(owner_id,sha256),
            CHECK ((state='ready')=(pdf_sha IS NOT NULL))
        )
    """)
    for table in ("office_locks", "office_handles", "office_previews"):
        enable_tenant_rls(table)
        protect_owner(table)
    op.execute(
        "GRANT SELECT,INSERT,DELETE,UPDATE(value,until) ON public.office_locks TO mantle_app"
    )
    op.execute(
        "GRANT SELECT,INSERT,DELETE,UPDATE(version_id) ON public.office_handles TO mantle_app"
    )
    op.execute("""GRANT SELECT,INSERT,UPDATE(attempt,state,updated_at,pdf_sha)
                  ON public.office_previews TO mantle_app""")


def downgrade() -> None:
    with maintenance():
        op.execute("""
        WITH counts AS (
          SELECT owner_id,pdf_sha,count(*) AS n FROM public.office_previews WHERE pdf_sha IS NOT NULL
          GROUP BY owner_id,pdf_sha
        )
        UPDATE public.blobs b SET refcount=b.refcount-c.n,
            zero_since=CASE WHEN b.refcount=c.n THEN CURRENT_TIMESTAMP ELSE NULL END
        FROM counts c WHERE b.owner_id=c.owner_id AND b.sha256=c.pdf_sha
    """)
    op.execute("DROP TABLE public.office_previews,public.office_handles,public.office_locks")
