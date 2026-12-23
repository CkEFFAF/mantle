"""Learning annotations, edit suggestions, additions (m31 §2.6, L-06)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0062"
down_revision = "0061"
branch_labels = None
depends_on = None

_TABLES = ("learn_annotations", "learn_edits", "learn_additions")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.learn_annotations (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          book_id uuid NOT NULL,
          anchor jsonb NOT NULL CHECK (jsonb_typeof(anchor) = 'object'),
          kind text NOT NULL CHECK (kind IN ('highlight','comment','ink','pin')),
          color text NOT NULL DEFAULT 'yellow' CHECK (color IN ('yellow','green','wavy')),
          body text NOT NULL DEFAULT '' CHECK (char_length(body) <= 2000),
          ink jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(ink) = 'array' AND jsonb_array_length(ink) <= 50),
          replies jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(replies) = 'array' AND jsonb_array_length(replies) <= 50),
          section_revision integer NOT NULL DEFAULT 1,
          orphaned boolean NOT NULL DEFAULT false,
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, book_id)
            REFERENCES public.learn_books (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE INDEX learn_annotations_owner_book_idx ON public.learn_annotations (owner_id, book_id);

        CREATE TABLE public.learn_edits (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          section_id uuid NOT NULL,
          block_idx integer NOT NULL CHECK (block_idx BETWEEN 0 AND 63),
          original jsonb NOT NULL CHECK (jsonb_typeof(original) = 'object'),
          edited text NOT NULL CHECK (char_length(edited) BETWEEN 1 AND 4000),
          source text NOT NULL CHECK (char_length(source) BETWEEN 1 AND 80),
          instruction text CHECK (instruction IS NULL OR char_length(instruction) <= 220),
          reason text NOT NULL DEFAULT '' CHECK (char_length(reason) <= 300),
          auto boolean NOT NULL DEFAULT false,
          state text NOT NULL CHECK (state IN ('pending','kept','reverted','dismissed')),
          decided_at timestamptz,
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, section_id)
            REFERENCES public.learn_sections (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE INDEX learn_edits_owner_section_idx ON public.learn_edits (owner_id, section_id, state);

        CREATE TABLE public.learn_additions (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          section_id uuid NOT NULL,
          after_block_idx integer NOT NULL CHECK (after_block_idx BETWEEN -1 AND 63),
          text text NOT NULL CHECK (char_length(text) BETWEEN 1 AND 2000),
          state text NOT NULL CHECK (state IN ('draft','body','note')),
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, section_id)
            REFERENCES public.learn_sections (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE INDEX learn_additions_owner_section_idx ON public.learn_additions (owner_id, section_id);
    """)
    for table in _TABLES:
        enable_tenant_rls(table)
        protect_owner(table)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO mantle_app")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE public.{table}")
