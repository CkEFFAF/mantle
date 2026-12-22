"""Papers, their parsed blocks, images, translations, marks and reading state (m33; P-01–P-05).

Marks and translations point at a block's anchor, not its row, so a new parse can replace every
block without deleting what the reader wrote.
"""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0096"
down_revision = "0095"
branch_labels = None
depends_on = None

TABLES = (
    "papers",
    "paper_blocks",
    "paper_media",
    "paper_translations",
    "paper_annotations",
    "paper_comment_replies",
    "paper_reading_state",
)


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.papers (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          scope_id text CHECK (char_length(scope_id) <= 1024),
          entry_id uuid,
          title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 500),
          authors jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(authors) = 'array'
            AND octet_length(authors::text) <= 65536),
          venue text NOT NULL DEFAULT '' CHECK (char_length(venue) <= 200),
          year int CHECK (year BETWEEN 1500 AND 2200),
          arxiv_id text CHECK (char_length(arxiv_id) BETWEEN 5 AND 40),
          doi text CHECK (char_length(doi) BETWEEN 5 AND 200),
          source_sha256 text CHECK (source_sha256 ~ '^[a-f0-9]{64}$'),
          page_count int CHECK (page_count BETWEEN 1 AND 5000),
          parse_status text NOT NULL DEFAULT 'pending'
            CHECK (parse_status IN ('pending','parsing','ready','failed')),
          parse_stage text NOT NULL DEFAULT 'queued'
            CHECK (parse_stage IN ('queued','fetch','extract','structure','save')),
          parse_progress real NOT NULL DEFAULT 0 CHECK (parse_progress BETWEEN 0 AND 1),
          parse_error text CHECK (parse_error ~ '^[a-z][a-z0-9_]{0,63}$'),
          parse_attempts jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(parse_attempts) = 'array'
            AND octet_length(parse_attempts::text) <= 8192),
          parser text CHECK (parser IN ('latex','mineru_device','mineru_cloud','pdf_layout')),
          structure_version int NOT NULL DEFAULT 0,
          -- What a bot is doing to this paper: {task: {status,done,total,bot,bot_id,error,at}}.
          assist jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(assist) = 'object'
            AND octet_length(assist::text) <= 4096),
          reading_status text NOT NULL DEFAULT 'unread'
            CHECK (reading_status IN ('unread','reading','read')),
          version int NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          CHECK (entry_id IS NOT NULL OR arxiv_id IS NOT NULL),
          FOREIGN KEY (scope_id, owner_kind, owner_id)
            REFERENCES public.scopes (id, owner_kind, owner_id) ON DELETE SET NULL (scope_id)
        );
        CREATE UNIQUE INDEX papers_arxiv_idx ON public.papers (owner_id, arxiv_id)
          WHERE arxiv_id IS NOT NULL;
        CREATE UNIQUE INDEX papers_doi_idx ON public.papers (owner_id, doi) WHERE doi IS NOT NULL;
        CREATE UNIQUE INDEX papers_source_idx ON public.papers (owner_id, source_sha256)
          WHERE source_sha256 IS NOT NULL;
        CREATE INDEX papers_owner_updated_idx ON public.papers (owner_id, updated_at DESC, id);

        CREATE TABLE public.paper_media (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          paper_id uuid NOT NULL,
          media_type text NOT NULL CHECK (media_type IN ('image/png','image/jpeg','image/webp')),
          width int NOT NULL CHECK (width BETWEEN 1 AND 10000),
          height int NOT NULL CHECK (height BETWEEN 1 AND 10000),
          data bytea NOT NULL CHECK (octet_length(data) BETWEEN 1 AND 2000000),
          PRIMARY KEY (owner_id, owner_kind, id),
          UNIQUE (owner_id, owner_kind, paper_id, id),
          FOREIGN KEY (owner_id, owner_kind, paper_id)
            REFERENCES public.papers (owner_id, owner_kind, id) ON DELETE CASCADE
        );

        CREATE TABLE public.paper_blocks (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          paper_id uuid NOT NULL,
          seq int NOT NULL CHECK (seq >= 0),
          kind text NOT NULL CHECK (kind IN ('heading','para','figure','table','equation','caption',
            'reference','footnote','chrome')),
          anchor text NOT NULL CHECK (anchor ~ '^[a-z][a-z0-9.-]{0,79}$'),
          section_no text NOT NULL DEFAULT '' CHECK (char_length(section_no) <= 20),
          level int NOT NULL DEFAULT 0 CHECK (level BETWEEN 0 AND 6),
          text text NOT NULL DEFAULT '' CHECK (char_length(text) <= 20000),
          latex text CHECK (char_length(latex) <= 20000),
          page int CHECK (page BETWEEN 1 AND 5000),
          bbox jsonb,
          media_id uuid,
          number text CHECK (char_length(number) <= 20),
          caption text NOT NULL DEFAULT '' CHECK (char_length(caption) <= 8000),
          cells jsonb CHECK (octet_length(cells::text) <= 262144),
          confidence real NOT NULL DEFAULT 1 CHECK (confidence BETWEEN 0 AND 1),
          source text NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, paper_id, seq),
          UNIQUE (owner_id, owner_kind, paper_id, anchor),
          FOREIGN KEY (owner_id, owner_kind, paper_id)
            REFERENCES public.papers (owner_id, owner_kind, id) ON DELETE CASCADE,
          FOREIGN KEY (owner_id, owner_kind, paper_id, media_id)
            REFERENCES public.paper_media (owner_id, owner_kind, paper_id, id)
        );

        CREATE TABLE public.paper_translations (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          paper_id uuid NOT NULL,
          anchor text NOT NULL,
          lang text NOT NULL CHECK (lang ~ '^[a-z]{2}(-[A-Z]{2})?$'),
          text text NOT NULL CHECK (char_length(text) BETWEEN 1 AND 20000),
          source_hash text NOT NULL CHECK (source_hash ~ '^[a-f0-9]{64}$'),
          author text NOT NULL DEFAULT '' CHECK (char_length(author) <= 80),
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, paper_id, lang, anchor),
          FOREIGN KEY (owner_id, owner_kind, paper_id)
            REFERENCES public.papers (owner_id, owner_kind, id) ON DELETE CASCADE
        );

        CREATE TABLE public.paper_annotations (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          paper_id uuid NOT NULL,
          anchor text NOT NULL CHECK (char_length(anchor) <= 80),
          kind text NOT NULL CHECK (kind IN ('key','highlight','comment')),
          start_at int,
          end_at int,
          quote text NOT NULL DEFAULT '' CHECK (char_length(quote) <= 2000),
          category text CHECK (category IN ('goal','contribution','method','claim','observation',
            'limitation')),
          summary text NOT NULL DEFAULT '' CHECK (char_length(summary) <= 300),
          body text NOT NULL DEFAULT '' CHECK (char_length(body) <= 8000),
          status text NOT NULL CHECK (status IN ('proposed','accepted','rejected')),
          created_by jsonb NOT NULL DEFAULT '{}' CHECK (octet_length(created_by::text) <= 1024),
          orphaned boolean NOT NULL DEFAULT false,
          version int NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          CHECK ((start_at IS NULL) = (end_at IS NULL) AND start_at < end_at AND start_at >= 0),
          CHECK ((kind = 'key') = (category IS NOT NULL)),
          FOREIGN KEY (owner_id, owner_kind, paper_id)
            REFERENCES public.papers (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE INDEX paper_annotations_paper_idx
          ON public.paper_annotations (owner_id, paper_id, category);
        CREATE INDEX paper_annotations_recent_idx
          ON public.paper_annotations (owner_id, updated_at DESC, id) WHERE kind <> 'key';

        CREATE TABLE public.paper_comment_replies (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          annotation_id uuid NOT NULL,
          author jsonb NOT NULL CHECK (octet_length(author::text) <= 1024),
          body text NOT NULL CHECK (char_length(body) BETWEEN 1 AND 4000),
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, annotation_id)
            REFERENCES public.paper_annotations (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE INDEX paper_comment_replies_annotation_idx
          ON public.paper_comment_replies (owner_id, annotation_id, created_at);

        CREATE TABLE public.paper_reading_state (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          paper_id uuid NOT NULL,
          last_anchor text NOT NULL DEFAULT '' CHECK (char_length(last_anchor) <= 80),
          progress real NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 1),
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, paper_id),
          FOREIGN KEY (owner_id, owner_kind, paper_id)
            REFERENCES public.papers (owner_id, owner_kind, id) ON DELETE CASCADE
        );
    """)
    for table in TABLES:
        enable_tenant_rls(table)
        protect_owner(table)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO mantle_app")


def downgrade() -> None:
    op.execute("DELETE FROM admin.jobs WHERE kind = 'paper.parse'")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE public.{table} CASCADE")
