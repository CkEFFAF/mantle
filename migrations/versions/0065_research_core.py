"""Research workbench core: ideas, variants, repos, links, counters (m32 §2.1, R-01)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0065"
down_revision = "0064"
branch_labels = None
depends_on = None

_TABLES = (
    "research_ideas",
    "research_variants",
    "research_repos",
    "research_links",
    "research_counters",
)


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.research_ideas (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          scope_id text NOT NULL CHECK (char_length(scope_id) <= 1024),
          slug text NOT NULL CHECK (slug ~ '^[a-z0-9][a-z0-9-]{0,47}$'),
          title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
          origin text NOT NULL DEFAULT '' CHECK (char_length(origin) <= 8000),
          status text NOT NULL CHECK (status IN ('idea','active','concluded','abandoned')),
          tags text[] NOT NULL DEFAULT '{}' CHECK (cardinality(tags) <= 16),
          conclusion text NOT NULL DEFAULT '' CHECK (char_length(conclusion) <= 8000),
          created_by jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(created_by) = 'object'),
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id)
        );
        CREATE UNIQUE INDEX research_ideas_owner_slug_idx ON public.research_ideas (owner_id, scope_id, slug);

        CREATE TABLE public.research_variants (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          idea_id uuid NOT NULL,
          parent_id uuid,
          slug text NOT NULL CHECK (slug ~ '^[a-z0-9][a-z0-9.-]{0,47}$'),
          title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
          change_summary text NOT NULL DEFAULT '' CHECK (char_length(change_summary) <= 2000),
          config jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(config) = 'object' AND octet_length(config::text) <= 65536),
          code_refs jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(code_refs) = 'array' AND jsonb_array_length(code_refs) <= 32),
          status text NOT NULL CHECK (status IN ('idea','ready','queued','running','done','abandoned')),
          result_summary text NOT NULL DEFAULT '' CHECK (char_length(result_summary) <= 4000),
          key_metric jsonb,
          created_by jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(created_by) = 'object'),
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, idea_id)
            REFERENCES public.research_ideas (owner_id, owner_kind, id) ON DELETE CASCADE,
          FOREIGN KEY (owner_id, owner_kind, parent_id)
            REFERENCES public.research_variants (owner_id, owner_kind, id) ON DELETE SET NULL (parent_id)
        );
        CREATE UNIQUE INDEX research_variants_owner_slug_idx ON public.research_variants (owner_id, idea_id, slug);

        CREATE TABLE public.research_repos (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          scope_id text NOT NULL CHECK (char_length(scope_id) <= 1024),
          name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 120),
          device_id uuid,
          path text NOT NULL CHECK (char_length(path) BETWEEN 1 AND 1024),
          remote_url text CHECK (remote_url IS NULL OR char_length(remote_url) <= 500),
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id)
        );
        CREATE INDEX research_repos_owner_scope_idx ON public.research_repos (owner_id, scope_id);

        CREATE TABLE public.research_links (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          src_kind text NOT NULL,
          src_id uuid NOT NULL,
          dst_kind text NOT NULL,
          dst_id uuid,
          dst_key text CHECK (dst_key IS NULL OR char_length(dst_key) <= 400),
          rel text NOT NULL CHECK (rel IN ('source','evidence','derived_from','uses_code','baseline_of','resolves','embeds','mentions')),
          origin text NOT NULL CHECK (origin IN ('field','mention','manual')),
          created_by jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(created_by) = 'object'),
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          CHECK ((dst_id IS NULL) <> (dst_key IS NULL))
        );
        CREATE UNIQUE INDEX research_links_owner_unique_idx
          ON public.research_links (owner_id, src_kind, src_id, dst_kind, coalesce(dst_id::text, dst_key), rel);
        CREATE INDEX research_links_owner_dst_idx ON public.research_links (owner_id, dst_kind, dst_id);
        CREATE INDEX research_links_owner_key_idx ON public.research_links (owner_id, dst_kind, dst_key);

        CREATE TABLE public.research_counters (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          scope_id text NOT NULL CHECK (char_length(scope_id) <= 1024),
          kind text NOT NULL CHECK (kind IN ('F','C','B','T','G','D','M')),
          next integer NOT NULL DEFAULT 1,
          PRIMARY KEY (owner_id, owner_kind, scope_id, kind)
        );
    """)
    for table in _TABLES:
        enable_tenant_rls(table)
        protect_owner(table)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO mantle_app")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE public.{table}")
