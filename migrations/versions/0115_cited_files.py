"""The whole text of a cited device file, so a source outlives its device (0019 §7)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0115"
down_revision = "0114"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.research_cited_files (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
            size integer NOT NULL CHECK (size>=0),
            content text NOT NULL,
            created_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,sha256)
        );
        CREATE INDEX research_citations_file_idx
            ON public.research_citations (owner_id,sha256) WHERE sha256 IS NOT NULL;
    """)
    enable_tenant_rls("research_cited_files")
    protect_owner("research_cited_files")
    op.execute("GRANT SELECT,INSERT,DELETE ON public.research_cited_files TO mantle_app")


def downgrade() -> None:
    # Quotes, lines and hashes stay; the older version opens files on their device.
    op.execute("DROP INDEX public.research_citations_file_idx")
    op.execute("DROP TABLE public.research_cited_files")
