"""Persist personal access tokens and owner-scoped grants."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.access_tokens (
            id uuid PRIMARY KEY,
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
            owner_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
            kind text NOT NULL CHECK (kind IN ('personal', 'agent_session', 'plugin')),
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
            prefix text COLLATE "C" NOT NULL UNIQUE CHECK (prefix ~ '^[A-Z2-7]{8}$'),
            secret_hash bytea NOT NULL CHECK (octet_length(secret_hash) = 32),
            key_id text COLLATE "C" NOT NULL CHECK (key_id ~ '^[0-9a-f]{8}$'),
            created_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL CHECK (expires_at > created_at),
            revoked_at timestamptz,
            last_used_at timestamptz,
            created_by_session uuid,
            CHECK (kind <> 'personal' OR created_by_session IS NOT NULL),
            UNIQUE (id, owner_kind, owner_id)
        )
    """)
    op.execute("""
        CREATE TABLE public.token_grants (
            id uuid PRIMARY KEY,
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
            owner_id uuid NOT NULL,
            token_id uuid NOT NULL,
            scope_pattern text NOT NULL CHECK (length(scope_pattern) BETWEEN 1 AND 1024),
            ops text[] NOT NULL CHECK (cardinality(ops) BETWEEN 1 AND 32),
            confirm text NOT NULL CHECK (confirm IN ('never', 'first', 'always')),
            FOREIGN KEY (token_id, owner_kind, owner_id)
                REFERENCES public.access_tokens (id, owner_kind, owner_id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX access_tokens_owner_idx ON public.access_tokens (owner_id, id DESC)")
    op.execute(
        "CREATE INDEX token_grants_owner_idx ON public.token_grants (owner_id, token_id, id)"
    )
    for relation in ("access_tokens", "token_grants"):
        enable_tenant_rls(relation)
        protect_owner(relation)
    op.execute("""
        GRANT SELECT (id, owner_kind, owner_id, kind, name, prefix, created_at, expires_at,
                      revoked_at, last_used_at, created_by_session),
              INSERT, UPDATE (revoked_at, last_used_at) ON public.access_tokens TO mantle_app
    """)
    op.execute("GRANT SELECT, INSERT ON public.token_grants TO mantle_app")
    op.execute("""
        CREATE POLICY token_prefix_resolution ON public.access_tokens FOR SELECT TO mantle_owner
        USING (owner_kind = 'user' AND session_user = 'mantle_app')
    """)
    op.execute("""
        CREATE FUNCTION public.mantle_resolve_token(p_prefix text)
          RETURNS TABLE (
            id uuid, owner_id uuid, secret_hash bytea, key_id text,
            expires_at timestamptz, revoked_at timestamptz, kind text
          )
          LANGUAGE sql STABLE STRICT SECURITY DEFINER
          SET search_path = pg_catalog, pg_temp
        AS $$
          SELECT t.id, t.owner_id, t.secret_hash, t.key_id, t.expires_at, t.revoked_at, t.kind
          FROM public.access_tokens AS t
          WHERE t.prefix = p_prefix AND t.owner_kind = 'user'
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION public.mantle_resolve_token(text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION public.mantle_resolve_token(text) TO mantle_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION public.mantle_resolve_token(text)")
    op.execute("DROP TABLE public.token_grants")
    op.execute("DROP TABLE public.access_tokens")
