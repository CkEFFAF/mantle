"""Quotes that were found word for word in a source when a Bot cited it (0019 §4)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0112"
down_revision = "0111"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.research_citations (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            scope_id text NOT NULL CHECK (char_length(scope_id) BETWEEN 1 AND 1024),
            number integer NOT NULL CHECK (number>0),
            bot_id uuid,
            ref text NOT NULL CHECK (char_length(ref)<=160),
            device_id uuid,
            device_name text NOT NULL CHECK (char_length(device_name)<=200),
            path text NOT NULL CHECK (char_length(path)<=1024),
            line integer CHECK (line>0),
            quote text NOT NULL CHECK (char_length(quote) BETWEEN 1 AND 1200),
            sha256 text CHECK (sha256 ~ '^[0-9a-f]{64}$'),
            checked_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,id),
            UNIQUE (owner_id,scope_id,number),
            CHECK ((ref='') = (path<>'')),
            FOREIGN KEY (bot_id,owner_kind,owner_id)
                REFERENCES public.bots(id,owner_kind,owner_id) ON DELETE SET NULL (bot_id),
            FOREIGN KEY (device_id,owner_kind,owner_id)
                REFERENCES public.devices(id,owner_kind,owner_id) ON DELETE SET NULL (device_id)
        );
        CREATE INDEX research_citations_bot_idx ON public.research_citations (owner_id,bot_id);
        CREATE INDEX research_citations_device_idx
            ON public.research_citations (owner_id,device_id);
    """)
    enable_tenant_rls("research_citations")
    protect_owner("research_citations")
    op.execute("GRANT SELECT,INSERT,UPDATE ON public.research_citations TO mantle_app")


def downgrade() -> None:
    # Marks in documents stay as text; the older version shows them as written.
    op.execute("DROP TABLE public.research_citations")
