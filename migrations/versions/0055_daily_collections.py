"""Daily collections: tables, typed fields, rows with sealed private values, row versions (m34 §2.2,
D-03). Inbox captures may now propose a collection row."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0055"
down_revision = "0054"
branch_labels = None
depends_on = None

_TABLES = ("daily_collections", "daily_fields", "daily_rows", "daily_row_versions")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.daily_collections (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          key text NOT NULL CHECK (key ~ '^[a-z][a-z0-9_]{0,39}$'),
          name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 40),
          icon text NOT NULL CHECK (char_length(icon) BETWEEN 1 AND 24),
          description text NOT NULL DEFAULT '' CHECK (char_length(description) <= 300),
          template_key text CHECK (template_key IS NULL OR char_length(template_key) <= 40),
          readers jsonb NOT NULL DEFAULT '{"mode":"none"}' CHECK (jsonb_typeof(readers) = 'object'),
          archived boolean NOT NULL DEFAULT false,
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id)
        );
        CREATE UNIQUE INDEX daily_collections_owner_key_idx
          ON public.daily_collections (owner_id, key);

        CREATE TABLE public.daily_fields (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          collection_id uuid NOT NULL,
          key text NOT NULL CHECK (key ~ '^[a-z][a-z0-9_]{0,39}$'),
          label text NOT NULL CHECK (char_length(label) BETWEEN 1 AND 40),
          type text NOT NULL CHECK (type IN ('text','longtext','date','datetime','number','money',
            'select','multiselect','url','bool')),
          options jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(options) = 'object'),
          private boolean NOT NULL DEFAULT false,
          expiry boolean NOT NULL DEFAULT false CHECK (NOT expiry OR type IN ('date','datetime')),
          required boolean NOT NULL DEFAULT false,
          idx integer NOT NULL CHECK (idx BETWEEN 0 AND 39),
          PRIMARY KEY (owner_id, owner_kind, collection_id, key),
          FOREIGN KEY (owner_id, owner_kind, collection_id)
            REFERENCES public.daily_collections (owner_id, owner_kind, id) ON DELETE CASCADE
        );

        CREATE TABLE public.daily_rows (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          collection_id uuid NOT NULL,
          data jsonb NOT NULL CHECK (jsonb_typeof(data) = 'object'
            AND octet_length(data::text) <= 16384),
          secret jsonb CHECK (secret IS NULL OR jsonb_typeof(secret) = 'object'),
          secret_keys text[] NOT NULL DEFAULT '{}',
          source jsonb NOT NULL DEFAULT '{"kind":"user"}' CHECK (jsonb_typeof(source) = 'object'),
          confirmed boolean NOT NULL DEFAULT true,
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, collection_id)
            REFERENCES public.daily_collections (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE INDEX daily_rows_owner_collection_idx
          ON public.daily_rows (owner_id, collection_id, updated_at DESC);

        CREATE TABLE public.daily_row_versions (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          row_id uuid NOT NULL,
          version integer NOT NULL,
          data jsonb NOT NULL,
          secret jsonb,
          secret_keys text[] NOT NULL DEFAULT '{}',
          actor text NOT NULL CHECK (char_length(actor) BETWEEN 1 AND 60),
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, row_id, version),
          FOREIGN KEY (owner_id, owner_kind, row_id)
            REFERENCES public.daily_rows (owner_id, owner_kind, id) ON DELETE CASCADE
        );

        ALTER TABLE public.daily_captures DROP CONSTRAINT daily_captures_kind_check;
        ALTER TABLE public.daily_captures ADD CONSTRAINT daily_captures_kind_check
          CHECK (kind IN ('todo','event','goal_progress','memory','row'));
    """)
    for table in _TABLES:
        enable_tenant_rls(table)
        protect_owner(table)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO mantle_app")


def downgrade() -> None:
    op.execute("""
        DELETE FROM public.daily_captures WHERE kind = 'row';
        ALTER TABLE public.daily_captures DROP CONSTRAINT daily_captures_kind_check;
        ALTER TABLE public.daily_captures ADD CONSTRAINT daily_captures_kind_check
          CHECK (kind IN ('todo','event','goal_progress','memory'));
    """)
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE public.{table}")
