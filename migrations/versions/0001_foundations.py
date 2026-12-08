"""Install extensions and establish transaction-scoped tenant isolation."""

from alembic import op

from migrations.rls import enable_tenant_rls

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DO $$ BEGIN
          IF current_setting('server_version_num')::integer < 160000 THEN
            RAISE EXCEPTION 'Mantle requires PostgreSQL 16 or later';
          END IF;
          IF current_user <> 'mantle_owner' THEN
            RAISE EXCEPTION 'Run migrations as the mantle_owner role';
          END IF;
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mantle_app'
                         AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls
                         AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolreplication)
             OR pg_has_role('mantle_app', 'mantle_owner', 'MEMBER') THEN
            RAISE EXCEPTION 'Provision an unprivileged mantle_app role before migrating';
          END IF;
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mantle_maintenance'
                         AND NOT rolcanlogin AND rolbypassrls AND NOT rolsuper)
             OR NOT pg_has_role('mantle_owner', 'mantle_maintenance', 'SET')
             OR pg_has_role('mantle_app', 'mantle_maintenance', 'MEMBER') THEN
            RAISE EXCEPTION 'Provision mantle_maintenance for data migrations before migrating';
          END IF;
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mantle_backup'
                         AND rolcanlogin AND rolbypassrls AND NOT rolsuper
                         AND NOT rolcreaterole AND NOT rolcreatedb) THEN
            RAISE EXCEPTION 'Provision the mantle_backup role before migrating';
          END IF;
        END $$
        """
    )
    op.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public")
    op.execute("CREATE EXTENSION IF NOT EXISTS citext WITH SCHEMA public")
    op.execute("CREATE TYPE public.owner_kind AS ENUM ('global', 'user', 'group')")
    op.execute("CREATE TYPE public.trust_level AS ENUM ('trusted', 'internal', 'untrusted')")
    # The body is a single expression with schema-qualified calls and no SET clause, so
    # PostgreSQL inlines it into each policy. Every branch compares owner_id, which lets
    # the planner use owner_id indexes. Without mantle.user_id every branch is false.
    op.execute(
        """
        CREATE FUNCTION public.mantle_can_read(o_kind public.owner_kind, o_id uuid)
        RETURNS boolean LANGUAGE sql STABLE PARALLEL SAFE AS $$
          SELECT
            (o_kind = 'global'
              AND o_id = '00000000-0000-0000-0000-000000000000'::uuid
              AND pg_catalog.current_setting('mantle.user_id', true) <> '')
            OR (o_kind = 'user'
              AND o_id = pg_catalog.nullif(
                pg_catalog.current_setting('mantle.user_id', true), '')::uuid)
            OR (o_kind = 'group'
              AND o_id = ANY (pg_catalog.nullif(
                pg_catalog.current_setting('mantle.group_ids', true), '')::uuid[])
              AND pg_catalog.current_setting('mantle.user_id', true) <> '')
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION public.mantle_can_read(public.owner_kind, uuid) FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.mantle_can_read(public.owner_kind, uuid) TO mantle_app"
    )
    op.execute("GRANT SELECT ON public.alembic_version TO mantle_app")
    # Scope ids are paths that start with their owner ("user:<id>", "group:<id>",
    # "global:<nil id>"), so different owners never compete for the same primary key.
    # The composite foreign key keeps every child under a parent with the same owner;
    # referential checks ignore row-level security, so this is the only safe form.
    op.execute(
        """
        CREATE TABLE public.scopes (
          id text COLLATE "C" PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          kind text NOT NULL,
          parent_id text COLLATE "C",
          title text,
          status text NOT NULL DEFAULT 'active',
          settings jsonb NOT NULL DEFAULT '{}',
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT scopes_owner_key UNIQUE (id, owner_kind, owner_id),
          CONSTRAINT scopes_parent_fkey FOREIGN KEY (parent_id, owner_kind, owner_id)
            REFERENCES public.scopes (id, owner_kind, owner_id),
          CONSTRAINT scopes_id_owner_prefix_check CHECK (
            id = owner_kind::text || ':' || owner_id::text
            OR starts_with(id, owner_kind::text || ':' || owner_id::text || '/')
          ),
          CONSTRAINT scopes_parent_not_self_check CHECK (parent_id IS DISTINCT FROM id)
        )
        """
    )
    op.execute("CREATE INDEX scopes_owner_parent_idx ON public.scopes (owner_id, parent_id)")
    enable_tenant_rls("scopes")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.scopes TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.scopes")
    op.execute("REVOKE SELECT ON public.alembic_version FROM mantle_app")
    op.execute("DROP FUNCTION public.mantle_can_read(public.owner_kind, uuid)")
    op.execute("DROP TYPE public.trust_level")
    op.execute("DROP TYPE public.owner_kind")
    # Extension ownership and lifetime are independent of Alembic revisions.
