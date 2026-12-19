"""Learning knowledge web: spaces, knowledge points, memberships, links, settings (m31 §2.1, L-01).

Sources, calibrations and the ``knowledge`` memory kind follow with L-02 / L-13.
"""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0057"
down_revision = "0056"
branch_labels = None
depends_on = None

_TABLES = ("learn_spaces", "learn_nodes", "learn_memberships", "learn_links", "learn_settings")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.learn_spaces (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 80),
          kind text NOT NULL CHECK (kind IN ('interview','research','work','hobby')),
          trunk_order uuid[] NOT NULL DEFAULT '{}' CHECK (cardinality(trunk_order) <= 12),
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id)
        );

        CREATE TABLE public.learn_nodes (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          label text NOT NULL CHECK (char_length(label) BETWEEN 1 AND 60),
          sense text NOT NULL DEFAULT '' CHECK (char_length(sense) <= 80),
          gist text NOT NULL DEFAULT '' CHECK (char_length(gist) <= 400),
          aliases text[] NOT NULL DEFAULT '{}' CHECK (cardinality(aliases) <= 8),
          known_state text NOT NULL CHECK (known_state IN ('none','inferred','confirmed','unsure')),
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id)
        );
        CREATE UNIQUE INDEX learn_nodes_owner_label_idx
          ON public.learn_nodes (owner_id, lower(label), sense);

        CREATE TABLE public.learn_memberships (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          space_id uuid NOT NULL,
          node_id uuid NOT NULL,
          role text NOT NULL CHECK (role IN ('trunk','detail','anchor')),
          state text NOT NULL CHECK (state IN ('todo','joined')),
          joined_at timestamptz,
          PRIMARY KEY (owner_id, owner_kind, space_id, node_id),
          FOREIGN KEY (owner_id, owner_kind, space_id)
            REFERENCES public.learn_spaces (owner_id, owner_kind, id) ON DELETE CASCADE,
          FOREIGN KEY (owner_id, owner_kind, node_id)
            REFERENCES public.learn_nodes (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE INDEX learn_memberships_owner_node_idx
          ON public.learn_memberships (owner_id, node_id);

        CREATE TABLE public.learn_links (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          src uuid NOT NULL,
          dst uuid NOT NULL CHECK (dst <> src),
          type text NOT NULL CHECK (type IN ('pre','cause','part','ana','con','ex','undecided')),
          note text NOT NULL DEFAULT '' CHECK (char_length(note) <= 200),
          reason text NOT NULL DEFAULT '' CHECK (char_length(reason) <= 200),
          confidence real NOT NULL DEFAULT 1 CHECK (confidence BETWEEN 0 AND 1),
          origin text NOT NULL CHECK (origin IN ('ai','material','user')),
          status text NOT NULL CHECK (status IN ('suggested','accepted','ignored')),
          verified boolean NOT NULL DEFAULT true,
          evidence jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(evidence) = 'array'
            AND jsonb_array_length(evidence) <= 3),
          created_by jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(created_by) = 'object'),
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          CHECK (type <> 'undecided' OR status = 'suggested'),
          FOREIGN KEY (owner_id, owner_kind, src)
            REFERENCES public.learn_nodes (owner_id, owner_kind, id) ON DELETE CASCADE,
          FOREIGN KEY (owner_id, owner_kind, dst)
            REFERENCES public.learn_nodes (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE UNIQUE INDEX learn_links_owner_pair_idx
          ON public.learn_links (owner_id, src, dst, type) WHERE status <> 'ignored';
        CREATE INDEX learn_links_owner_src_idx ON public.learn_links (owner_id, src);
        CREATE INDEX learn_links_owner_dst_idx ON public.learn_links (owner_id, dst);
        CREATE INDEX learn_links_owner_status_idx
          ON public.learn_links (owner_id, status, verified);

        CREATE TABLE public.learn_settings (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          auto_threshold real NOT NULL CHECK (auto_threshold BETWEEN 0.70 AND 0.95),
          auto_types text[] NOT NULL,
          ask_batch integer NOT NULL CHECK (ask_batch BETWEEN 3 AND 10),
          auto_calibrate boolean NOT NULL,
          version integer NOT NULL DEFAULT 1,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind)
        );
    """)
    for table in _TABLES:
        enable_tenant_rls(table)
        protect_owner(table)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO mantle_app")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE public.{table}")
