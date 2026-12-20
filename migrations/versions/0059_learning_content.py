"""Learning content: books, chapters, sections, section revisions, notes (m31 §2.2, L-03)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0059"
down_revision = "0058"
branch_labels = None
depends_on = None

_TABLES = (
    "learn_books",
    "learn_chapters",
    "learn_sections",
    "learn_section_revisions",
    "learn_notes",
)


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.learn_books (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          space_id uuid NOT NULL,
          title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 80),
          goal text NOT NULL CHECK (goal IN ('interview','research','work','hobby')),
          depth text NOT NULL CHECK (depth IN ('quick','system','deep')),
          "desc" text NOT NULL DEFAULT '' CHECK (char_length("desc") <= 400),
          status text NOT NULL CHECK (status IN ('generating','awaiting_approval','done','archived')),
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, space_id)
            REFERENCES public.learn_spaces (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE INDEX learn_books_owner_created_idx ON public.learn_books (owner_id, created_at DESC);

        CREATE TABLE public.learn_chapters (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          book_id uuid NOT NULL,
          idx integer NOT NULL CHECK (idx BETWEEN 0 AND 49),
          title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 80),
          node_ids uuid[] NOT NULL DEFAULT '{}' CHECK (cardinality(node_ids) <= 40),
          status text NOT NULL CHECK (status IN ('outline','queued','writing','draft','final')),
          outline jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(outline) = 'object'),
          read_minutes integer NOT NULL DEFAULT 0 CHECK (read_minutes BETWEEN 0 AND 600),
          finalized_snapshot jsonb,
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, book_id)
            REFERENCES public.learn_books (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE UNIQUE INDEX learn_chapters_owner_book_idx
          ON public.learn_chapters (owner_id, book_id, idx);

        CREATE TABLE public.learn_sections (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          chapter_id uuid NOT NULL,
          idx integer NOT NULL CHECK (idx BETWEEN 0 AND 19),
          title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 80),
          blocks jsonb NOT NULL CHECK (jsonb_typeof(blocks) = 'array'
            AND jsonb_array_length(blocks) <= 64 AND octet_length(blocks::text) <= 65536),
          authors jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(authors) = 'array'),
          review text NOT NULL CHECK (review IN ('pending','ok','wrong')),
          feedback text NOT NULL DEFAULT '' CHECK (char_length(feedback) <= 500),
          rewrites integer NOT NULL DEFAULT 0,
          revision integer NOT NULL DEFAULT 1,
          read_at timestamptz,
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, chapter_id)
            REFERENCES public.learn_chapters (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE UNIQUE INDEX learn_sections_owner_chapter_idx
          ON public.learn_sections (owner_id, chapter_id, idx);

        CREATE TABLE public.learn_section_revisions (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          section_id uuid NOT NULL,
          revision integer NOT NULL,
          blocks jsonb NOT NULL,
          source text NOT NULL CHECK (char_length(source) BETWEEN 1 AND 80),
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, section_id, revision),
          FOREIGN KEY (owner_id, owner_kind, section_id)
            REFERENCES public.learn_sections (owner_id, owner_kind, id) ON DELETE CASCADE
        );

        CREATE TABLE public.learn_notes (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          space_id uuid NOT NULL,
          title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
          body text NOT NULL CHECK (char_length(body) <= 20000),
          origin text NOT NULL CHECK (origin IN ('reading','feynman','review','interview','manual','answer')),
          public boolean NOT NULL DEFAULT false,
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, space_id)
            REFERENCES public.learn_spaces (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE INDEX learn_notes_owner_space_idx ON public.learn_notes (owner_id, space_id, created_at DESC);
    """)
    for table in _TABLES:
        enable_tenant_rls(table)
        protect_owner(table)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO mantle_app")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE public.{table}")
