"""Deterministic board definitions and immutable table/figure snapshots (m32 §2.6)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0073"
down_revision = "0072"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.research_boards (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            scope_id text NOT NULL CHECK (char_length(scope_id)<=1024),
            name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 120),
            definition jsonb NOT NULL CHECK (jsonb_typeof(definition)='object'
                AND octet_length(definition::text)<=65536),
            baseline_id uuid,
            designed_by jsonb NOT NULL CHECK (jsonb_typeof(designed_by)='object'),
            revision integer NOT NULL CHECK (revision>0),
            version integer NOT NULL CHECK (version>0),
            updated_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,owner_kind,id),
            FOREIGN KEY (owner_id,owner_kind,baseline_id)
                REFERENCES public.research_baselines (owner_id,owner_kind,id)
        );
        CREATE INDEX research_boards_scope_idx
            ON public.research_boards(owner_id,scope_id,updated_at DESC,id);
        CREATE TABLE public.research_snapshots (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            scope_id text COLLATE "C" NOT NULL CHECK (char_length(scope_id)<=1024),
            code text NOT NULL CHECK (code ~ '^[TG]-[0-9]{1,10}$'),
            series_ref uuid,
            kind text NOT NULL CHECK ((kind='table' AND left(code,1)='T' AND series_ref IS NULL)
                                     OR (kind='figure' AND left(code,1)='G')),
            spec jsonb NOT NULL CHECK (jsonb_typeof(spec)='object'),
            cells jsonb NOT NULL CHECK (jsonb_typeof(cells)='array'),
            input_hash text NOT NULL CHECK (input_hash ~ '^[a-f0-9]{64}$'),
            created_by jsonb NOT NULL CHECK (jsonb_typeof(created_by)='object'),
            version_no integer NOT NULL CHECK (version_no>0),
            created_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,owner_kind,id),
            UNIQUE(owner_id,scope_id,code,version_no),
            FOREIGN KEY (owner_id,scope_id,series_ref)
                REFERENCES public.library_items (owner_id,scope_id,id)
        );
    """)
    for table in ("research_boards", "research_snapshots"):
        enable_tenant_rls(table)
        protect_owner(table)
    op.execute("""
        GRANT SELECT,INSERT,UPDATE ON public.research_boards TO mantle_app;
        GRANT SELECT,INSERT ON public.research_snapshots TO mantle_app;
    """)


def downgrade() -> None:
    op.execute("DROP TABLE public.research_snapshots")
    op.execute("DROP TABLE public.research_boards")
