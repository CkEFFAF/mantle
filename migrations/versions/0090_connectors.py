"""Personal MCP connectors, owned workspace links, and tool catalog review history."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0090"
down_revision = "0089"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.connectors (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 40 AND btrim(name)=name),
            transport text NOT NULL DEFAULT 'http' CHECK (transport='http'),
            url text NOT NULL CHECK (char_length(url) BETWEEN 9 AND 3072 AND url LIKE 'https://%'
                AND url !~ '[[:space:]?#@]'),
            auth_kind text NOT NULL CHECK (auth_kind IN ('none','bearer')),
            secret bytea,
            secret_kid text,
            tools jsonb NOT NULL CHECK (jsonb_typeof(tools)='array'
                AND jsonb_array_length(tools)<=200 AND octet_length(tools::text)<=65536),
            tool_policy jsonb NOT NULL CHECK (jsonb_typeof(tool_policy)='object'
                AND octet_length(tool_policy::text)<=65536),
            status text NOT NULL CHECK (status IN ('ok','auth_required','unreachable','disabled')),
            checked_at timestamptz,
            version integer NOT NULL DEFAULT 1 CHECK (version>0),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,owner_kind,id),
            UNIQUE (owner_id,name),
            CHECK ((auth_kind='none' AND secret IS NULL AND secret_kid IS NULL) OR
                (auth_kind='bearer' AND secret IS NOT NULL AND secret_kid IS NOT NULL
                    AND octet_length(secret) BETWEEN 29 AND 8220 AND secret_kid ~ '^[0-9a-f]{8}$'))
        );
        CREATE TABLE public.connector_workspaces (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            connector_id uuid NOT NULL,
            workspace_id uuid NOT NULL,
            PRIMARY KEY (owner_id,owner_kind,connector_id,workspace_id),
            FOREIGN KEY (owner_id,owner_kind,connector_id)
                REFERENCES public.connectors(owner_id,owner_kind,id) ON DELETE CASCADE,
            FOREIGN KEY (owner_id,owner_kind,workspace_id)
                REFERENCES public.workspaces(owner_id,owner_kind,id) ON DELETE CASCADE
        );
        CREATE INDEX connector_workspaces_by_workspace_idx
            ON public.connector_workspaces (owner_id,owner_kind,workspace_id,connector_id);
        CREATE TABLE public.connector_tool_changes (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            connector_id uuid NOT NULL,
            id uuid NOT NULL,
            at timestamptz NOT NULL,
            added text[] NOT NULL,
            removed text[] NOT NULL,
            changed text[] NOT NULL,
            acknowledged boolean NOT NULL DEFAULT false,
            PRIMARY KEY (owner_id,owner_kind,connector_id,id),
            FOREIGN KEY (owner_id,owner_kind,connector_id)
                REFERENCES public.connectors(owner_id,owner_kind,id) ON DELETE CASCADE,
            CHECK (cardinality(added)<=200 AND cardinality(removed)<=200
                AND cardinality(changed)<=200)
        );
        CREATE INDEX connector_tool_changes_recent_idx
            ON public.connector_tool_changes (owner_id,owner_kind,connector_id,at DESC,id DESC);
        GRANT SELECT, INSERT, DELETE,
            UPDATE(name,auth_kind,secret,secret_kid,tools,tool_policy,status,checked_at,version,updated_at)
            ON public.connectors TO mantle_app;
        GRANT SELECT, INSERT, DELETE ON public.connector_workspaces TO mantle_app;
        GRANT SELECT, INSERT, UPDATE(acknowledged) ON public.connector_tool_changes TO mantle_app;
    """)
    for table in ("connectors", "connector_workspaces", "connector_tool_changes"):
        enable_tenant_rls(table)
        protect_owner(table)


def downgrade() -> None:
    op.execute("""
        DROP TABLE public.connector_tool_changes;
        DROP TABLE public.connector_workspaces;
        DROP TABLE public.connectors;
    """)
