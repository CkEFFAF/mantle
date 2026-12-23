"""Cloudflare accounts that only build and query the semantic index (m02 §4.6)."""

from alembic import op

revision = "0110"
down_revision = "0109"
branch_labels = None
depends_on = None

_CHAT = "'openai_compat', 'openai', 'deepseek', 'opencode_go', 'anthropic'"
_URL = "^https://api\\.cloudflare\\.com/client/v4/accounts/[0-9a-f]{32}/ai/v1$"
_EXIST = "embedding_accounts_exist()"


def _defer(condition: str) -> None:
    op.execute(f"""
        CREATE OR REPLACE FUNCTION admin.defer_episode_job(p_id bigint, p_attempt integer, p_now timestamptz, p_after timestamptz)
        RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          WITH original AS (
            DELETE FROM admin.jobs AS j WHERE j.id = p_id AND j.attempts = p_attempt
              AND j.owner_id = NULLIF(pg_catalog.current_setting('mantle.user_id', true), '')::uuid
              AND j.completed_at IS NULL AND j.locked_until > p_now AND p_after > p_now
              AND ({condition})
            RETURNING *
          ), replacement AS (
            INSERT INTO admin.jobs (lane, kind, owner_id, payload, priority, run_after,
              max_attempts, idempotency_key, created_at)
            SELECT lane, kind, owner_id, payload, priority, p_after,
              max_attempts - attempts + 1, idempotency_key, created_at FROM original RETURNING id
          )
          SELECT EXISTS (SELECT FROM replacement)
        $$;
    """)


def upgrade() -> None:
    op.execute(f"""
        ALTER TABLE public.provider_accounts
          DROP CONSTRAINT provider_accounts_adapter_check,
          ADD CONSTRAINT provider_accounts_adapter_check CHECK (
            adapter IN ({_CHAT})
            OR (adapter = 'cloudflare' AND base_url IS NOT NULL AND base_url ~ '{_URL}')
          );
        GRANT SELECT (adapter, status) ON public.provider_accounts TO mantle_maintenance;
        CREATE FUNCTION admin.{_EXIST} RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          SELECT EXISTS (SELECT FROM public.provider_accounts
            WHERE adapter = 'cloudflare' AND status <> 'invalid')
        $$;
        GRANT CREATE ON SCHEMA admin TO mantle_maintenance;
        ALTER FUNCTION admin.{_EXIST} OWNER TO mantle_maintenance;
        REVOKE ALL ON FUNCTION admin.{_EXIST} FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION admin.{_EXIST} TO mantle_app;
        REVOKE CREATE ON SCHEMA admin FROM mantle_maintenance;
    """)
    # Memories wait for a hosted model too, instead of spending their attempts.
    _defer("j.kind IN ('episode.close', 'memory.embed')")


def downgrade() -> None:
    _defer("j.kind = 'episode.close' OR (j.kind = 'memory.embed' AND j.payload ? 'episode_id')")
    op.execute(f"DROP FUNCTION admin.{_EXIST}")
    op.execute(
        "REVOKE SELECT (adapter, status) ON public.provider_accounts FROM mantle_maintenance"
    )
    # The older release cannot use these accounts, and its check refuses them.
    op.execute(f"""
        ALTER TABLE public.provider_accounts NO FORCE ROW LEVEL SECURITY;
        DELETE FROM public.provider_accounts WHERE adapter = 'cloudflare';
        ALTER TABLE public.provider_accounts FORCE ROW LEVEL SECURITY;
        ALTER TABLE public.provider_accounts
          DROP CONSTRAINT provider_accounts_adapter_check,
          ADD CONSTRAINT provider_accounts_adapter_check CHECK (adapter IN ({_CHAT}));
    """)
