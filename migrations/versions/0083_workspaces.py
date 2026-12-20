"""Personal domain preferences and ordered memberships. Seed on first access (m35 §2.1)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0083"
down_revision = "0082"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.workspaces (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            key text NOT NULL CHECK (key IN ('research','learning','daily')
                OR key ~ '^c-[a-z0-9-]{0,23}[a-z0-9]$'),
            scope_id text COLLATE "C" NOT NULL
                CHECK (scope_id='user:' || owner_id::text || '/domain:' || key),
            scope_kind text NOT NULL DEFAULT 'domain' CHECK (scope_kind='domain'),
            title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 20 AND btrim(title)<>''),
            icon text NOT NULL CHECK (icon IN (
                'research','learning','daily','folder','book','flask',
                'calendar','code','star','briefcase','grid'
            )),
            idx integer NOT NULL CHECK (idx>=0),
            hidden boolean NOT NULL,
            settings jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(settings)='object'
                AND octet_length(settings::text)<=16384),
            version integer NOT NULL DEFAULT 1 CHECK (version>0),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,owner_kind,id),
            UNIQUE (owner_id,key),
            FOREIGN KEY (owner_id,owner_kind,scope_id,scope_kind)
                REFERENCES public.scopes(owner_id,owner_kind,id,kind) ON DELETE CASCADE
        );
        CREATE TABLE public.workspace_bots (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            workspace_id uuid NOT NULL,
            bot_id uuid NOT NULL,
            "primary" boolean NOT NULL,
            idx integer NOT NULL CHECK (idx>=0),
            added_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,workspace_id,bot_id),
            UNIQUE (owner_id,workspace_id,idx),
            FOREIGN KEY (owner_id,owner_kind,workspace_id)
                REFERENCES public.workspaces(owner_id,owner_kind,id) ON DELETE CASCADE,
            FOREIGN KEY (bot_id,owner_kind,owner_id)
                REFERENCES public.bots(id,owner_kind,owner_id) ON DELETE CASCADE
        );
        CREATE UNIQUE INDEX workspace_bots_primary_idx
            ON public.workspace_bots(owner_id,bot_id) WHERE "primary";
        GRANT SELECT, INSERT, DELETE, UPDATE(title,icon,idx,hidden,settings,version,updated_at)
            ON public.workspaces TO mantle_app;
        GRANT SELECT, INSERT, DELETE, UPDATE("primary") ON public.workspace_bots TO mantle_app;
    """)
    for table in ("workspaces", "workspace_bots"):
        enable_tenant_rls(table)
        protect_owner(table)
    # Prevent accidental deletion through the application role as well as the public API.
    op.execute("""
        CREATE POLICY keep_builtins ON public.workspaces AS RESTRICTIVE
            FOR DELETE TO mantle_app USING (key LIKE 'c-%')
    """)


def downgrade() -> None:
    # Removing preferences must preserve existing domains, bots, projects and conversations.
    op.execute("""
        DROP TABLE public.workspace_bots;
        DROP TABLE public.workspaces;
    """)
