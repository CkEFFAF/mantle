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
        END $$
        """
    )
    op.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public")
    op.execute("CREATE EXTENSION IF NOT EXISTS citext WITH SCHEMA public")
    op.execute("CREATE TYPE public.owner_kind AS ENUM ('global', 'user', 'group')")
    op.execute("CREATE TYPE public.trust_level AS ENUM ('trusted', 'internal', 'untrusted')")
    op.execute(
        """
        CREATE FUNCTION public.mantle_can_read(o_kind public.owner_kind, o_id uuid)
        RETURNS boolean LANGUAGE SQL STABLE SET search_path = pg_catalog AS $$
          SELECT COALESCE(
            CASE WHEN nullif(current_setting('mantle.user_id', true), '') IS NOT NULL THEN
              CASE o_kind
                WHEN 'global' THEN true
                WHEN 'user' THEN o_id = nullif(current_setting('mantle.user_id', true), '')::uuid
                WHEN 'group' THEN o_id = ANY(
                  coalesce(nullif(current_setting('mantle.group_ids', true), ''), '{}')::uuid[]
                )
              END
            END,
            false
          )
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION public.mantle_can_read(public.owner_kind, uuid) FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.mantle_can_read(public.owner_kind, uuid) TO mantle_app"
    )
    op.execute(
        """
        CREATE TABLE public.scopes (
          id text COLLATE "C" PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          kind text NOT NULL,
          parent_id text REFERENCES public.scopes,
          title text,
          status text NOT NULL DEFAULT 'active',
          settings jsonb NOT NULL DEFAULT '{}',
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX scopes_owner_parent_idx ON public.scopes (owner_id, parent_id)")
    enable_tenant_rls("scopes")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.scopes TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.scopes")
    op.execute("DROP FUNCTION public.mantle_can_read(public.owner_kind, uuid)")
    op.execute("DROP TYPE public.trust_level")
    op.execute("DROP TYPE public.owner_kind")
    # Extension ownership and lifetime are independent of Alembic revisions.
