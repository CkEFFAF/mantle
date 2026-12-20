"""Learning sources: materials the learner adds, and what extraction took from them (m31 §2.1, L-02).

The text is stored on the row (≤ 200 000 characters) rather than as a library item; it is
untrusted and only feeds extraction and quotes.
"""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0058"
down_revision = "0057"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.learn_sources (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          space_id uuid,
          kind text NOT NULL CHECK (kind IN ('paste','conversation','library','research','paper')),
          title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
          text text NOT NULL CHECK (char_length(text) BETWEEN 1 AND 200000),
          sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
          status text NOT NULL CHECK (status IN ('ready','extracting','removed')),
          added_nodes uuid[] NOT NULL DEFAULT '{}',
          added_links uuid[] NOT NULL DEFAULT '{}',
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, space_id)
            REFERENCES public.learn_spaces (owner_id, owner_kind, id) ON DELETE SET NULL (space_id)
        );
        CREATE UNIQUE INDEX learn_sources_owner_sha_idx
          ON public.learn_sources (owner_id, sha256) WHERE status <> 'removed';
        CREATE INDEX learn_sources_owner_created_idx
          ON public.learn_sources (owner_id, created_at DESC);
    """)
    enable_tenant_rls("learn_sources")
    protect_owner("learn_sources")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.learn_sources TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.learn_sources")
