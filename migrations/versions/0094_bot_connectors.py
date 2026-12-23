"""Personal Bot grants for external connectors (0011 §2; m35 §4.3)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0094"
down_revision = "0093"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.bot_connectors (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            bot_id uuid NOT NULL,
            connector_id uuid NOT NULL,
            grant_id uuid NOT NULL,
            tools text[] NOT NULL CHECK (cardinality(tools)<=200
                AND array_position(tools,NULL) IS NULL AND octet_length(tools::text)<=32768),
            PRIMARY KEY (owner_id,owner_kind,bot_id,connector_id),
            UNIQUE (owner_id,owner_kind,grant_id),
            FOREIGN KEY (bot_id,owner_kind,owner_id)
                REFERENCES public.bots(id,owner_kind,owner_id) ON DELETE CASCADE,
            FOREIGN KEY (owner_id,owner_kind,connector_id)
                REFERENCES public.connectors(owner_id,owner_kind,id) ON DELETE CASCADE
        );
        CREATE INDEX bot_connectors_by_connector_idx
            ON public.bot_connectors (owner_id,owner_kind,connector_id,bot_id);
        GRANT SELECT, INSERT, DELETE, UPDATE(grant_id,tools)
            ON public.bot_connectors TO mantle_app;
    """)
    enable_tenant_rls("bot_connectors")
    protect_owner("bot_connectors")


def downgrade() -> None:
    op.execute("DROP TABLE public.bot_connectors")
