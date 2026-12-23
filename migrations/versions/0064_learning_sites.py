"""Learning public sites (m31 §2.8, §4.14; L-12): a published snapshot of finalized chapters.

Readers reach a site without a session, so the snapshot is found through a SECURITY DEFINER
function that returns only the manifest of a live site (like calendar feeds, 0056).
"""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0064"
down_revision = "0063"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.learn_sites (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          book_id uuid NOT NULL,
          slug text NOT NULL CHECK (slug ~ '^[a-z0-9]{12,32}$'),
          manifest jsonb NOT NULL CHECK (jsonb_typeof(manifest) = 'object' AND octet_length(manifest::text) <= 1048576),
          published_at timestamptz NOT NULL,
          revoked_at timestamptz,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, book_id)
            REFERENCES public.learn_books (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE UNIQUE INDEX learn_sites_slug_idx ON public.learn_sites (slug);
        CREATE UNIQUE INDEX learn_sites_owner_book_live_idx
          ON public.learn_sites (owner_id, book_id) WHERE revoked_at IS NULL;
    """)
    enable_tenant_rls("learn_sites")
    protect_owner("learn_sites")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.learn_sites TO mantle_app")
    op.execute("""
        CREATE FUNCTION public.mantle_learning_site(p_slug text)
        RETURNS TABLE(manifest jsonb, published_at timestamptz)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
          SELECT s.manifest, s.published_at FROM public.learn_sites s
          JOIN auth.users u ON u.id = s.owner_id AND u.status = 'active'
          WHERE s.slug = p_slug AND s.revoked_at IS NULL
        $$
    """)
    signature = "public.mantle_learning_site(text)"
    op.execute("GRANT CREATE ON SCHEMA public TO mantle_maintenance")
    op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO mantle_app")
    op.execute(f"ALTER FUNCTION {signature} OWNER TO mantle_maintenance")
    op.execute("REVOKE CREATE ON SCHEMA public FROM mantle_maintenance")


def downgrade() -> None:
    op.execute("DROP FUNCTION public.mantle_learning_site(text)")
    op.execute("DROP TABLE public.learn_sites")
