"""Learning visuals and blackboard lessons (m31 §2.4, L-07 / L-08). Audio stays in the browser."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0063"
down_revision = "0062"
branch_labels = None
depends_on = None

_TABLES = ("learn_visuals", "learn_lessons")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.learn_visuals (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          space_id uuid NOT NULL,
          key text NOT NULL CHECK (key ~ '^[a-z0-9][a-z0-9-]{0,39}$'),
          title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 80),
          kind text NOT NULL CHECK (kind IN ('flow','lab','structure','sequence')),
          node_ids uuid[] NOT NULL DEFAULT '{}' CHECK (cardinality(node_ids) <= 12),
          spec jsonb NOT NULL CHECK (jsonb_typeof(spec) = 'object' AND octet_length(spec::text) <= 65536),
          explanation jsonb NOT NULL CHECK (jsonb_typeof(explanation) = 'object' AND octet_length(explanation::text) <= 16384),
          origin text NOT NULL CHECK (origin IN ('builtin','agent','user')),
          executor text NOT NULL DEFAULT '' CHECK (char_length(executor) <= 80),
          status text NOT NULL CHECK (status IN ('candidate','approved','rejected')),
          reject_reason text NOT NULL DEFAULT '' CHECK (char_length(reject_reason) <= 300),
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, space_id)
            REFERENCES public.learn_spaces (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE UNIQUE INDEX learn_visuals_owner_key_idx ON public.learn_visuals (owner_id, space_id, key);

        CREATE TABLE public.learn_lessons (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          section_id uuid NOT NULL,
          title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 80),
          beats jsonb NOT NULL CHECK (jsonb_typeof(beats) = 'array' AND jsonb_array_length(beats) BETWEEN 1 AND 40),
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, section_id)
            REFERENCES public.learn_sections (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE INDEX learn_lessons_owner_section_idx ON public.learn_lessons (owner_id, section_id);
    """)
    for table in _TABLES:
        enable_tenant_rls(table)
        protect_owner(table)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO mantle_app")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE public.{table}")
