"""Add usage records, hourly totals, quota windows and user usage limits."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

_TOKENS = "bigint NOT NULL DEFAULT 0 CHECK ({0} >= 0)"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE public.usage_records (
          id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          ts timestamptz NOT NULL,
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          account_id uuid NOT NULL,
          account_kind text NOT NULL CHECK (account_kind IN ('user', 'instance')),
          model text NOT NULL CHECK (pg_catalog.char_length(model) BETWEEN 1 AND 128),
          bot_id uuid,
          scope_id text COLLATE "C" CHECK (pg_catalog.char_length(scope_id) <= 1024),
          task_id uuid,
          run_id uuid,
          input_tokens {_TOKENS.format("input_tokens")},
          cached_tokens {_TOKENS.format("cached_tokens")},
          output_tokens {_TOKENS.format("output_tokens")},
          reasoning_tokens {_TOKENS.format("reasoning_tokens")},
          cost_estimate numeric(14, 6) CHECK (cost_estimate >= 0),
          currency text CHECK (currency IN ('usd', 'cny')),
          rate_period text NOT NULL DEFAULT 'standard'
            CHECK (rate_period IN ('standard', 'peak', 'off_peak')),
          provider_cost numeric(14, 6) CHECK (provider_cost >= 0),
          latency_ms integer CHECK (latency_ms >= 0),
          first_token_ms integer CHECK (first_token_ms >= 0),
          outcome text NOT NULL CHECK (outcome IN ('ok', 'error', 'rate_limited', 'cancelled')),
          request_id text CHECK (pg_catalog.char_length(request_id) <= 200),
          CONSTRAINT usage_records_cost_currency_check
            CHECK ((cost_estimate IS NULL) = (currency IS NULL))
        )
        """
    )
    op.execute("CREATE INDEX usage_records_owner_ts_idx ON public.usage_records (owner_id, ts)")
    op.execute("CREATE INDEX usage_records_ts_brin ON public.usage_records USING brin (ts)")
    enable_tenant_rls("usage_records")
    protect_owner("usage_records")

    op.execute(
        f"""
        CREATE TABLE public.usage_hourly (
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          hour timestamptz NOT NULL CHECK (pg_catalog.date_trunc('hour', hour, 'UTC') = hour),
          account_id uuid NOT NULL,
          model text NOT NULL,
          bot_id uuid,
          scope_id text COLLATE "C",
          currency text CHECK (currency IN ('usd', 'cny')),
          input_tokens {_TOKENS.format("input_tokens")},
          cached_tokens {_TOKENS.format("cached_tokens")},
          output_tokens {_TOKENS.format("output_tokens")},
          reasoning_tokens {_TOKENS.format("reasoning_tokens")},
          cost numeric(16, 6) NOT NULL DEFAULT 0 CHECK (cost >= 0),
          requests integer NOT NULL DEFAULT 0 CHECK (requests >= 0),
          errors integer NOT NULL DEFAULT 0 CHECK (errors >= 0),
          CONSTRAINT usage_hourly_bucket_key UNIQUE NULLS NOT DISTINCT
            (owner_id, hour, account_id, model, bot_id, scope_id, currency)
        )
        """
    )
    enable_tenant_rls("usage_hourly")
    protect_owner("usage_hourly")

    op.execute(
        """
        CREATE TABLE public.quota_windows (
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          account_id uuid NOT NULL,
          kind text NOT NULL CHECK (kind IN
            ('rolling_5h', 'daily', 'weekly', 'monthly', 'balance', 'rpm', 'tpm')),
          source text NOT NULL CHECK (source IN ('provider', 'mantle', 'user')),
          limit_value numeric(18, 6),
          used_value numeric(18, 6),
          unit text NOT NULL CHECK (unit IN ('usd', 'cny', 'tokens', 'requests', 'percent')),
          status text NOT NULL CHECK (status IN ('ok', 'near', 'limited')),
          resets_at timestamptz,
          observed_at timestamptz NOT NULL,
          details jsonb NOT NULL DEFAULT '{}'
            CHECK (pg_catalog.jsonb_typeof(details) = 'object'
                   AND pg_catalog.octet_length(details::text) <= 4096),
          PRIMARY KEY (owner_id, account_id, kind, source)
        )
        """
    )
    enable_tenant_rls("quota_windows")
    protect_owner("quota_windows")

    op.execute(
        """
        CREATE TABLE public.usage_limits (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          label text NOT NULL CHECK (pg_catalog.char_length(label) BETWEEN 1 AND 80),
          target jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(target) = 'object'
            AND pg_catalog.octet_length(target::text) <= 512),
          period text NOT NULL CHECK (period IN ('day', 'week', 'month', 'task')),
          amount numeric(18, 6) NOT NULL CHECK (amount > 0),
          unit text NOT NULL CHECK (unit IN ('usd', 'cny', 'tokens', 'requests')),
          action text NOT NULL CHECK (action IN ('warn', 'ask', 'pause', 'switch')),
          switch_profile text CHECK (pg_catalog.char_length(switch_profile) <= 64),
          version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          CONSTRAINT usage_limits_switch_check
            CHECK ((action = 'switch') = (switch_profile IS NOT NULL))
        )
        """
    )
    op.execute("CREATE INDEX usage_limits_owner_idx ON public.usage_limits (owner_id)")
    enable_tenant_rls("usage_limits")
    protect_owner("usage_limits")

    op.execute("GRANT SELECT, INSERT ON public.usage_records TO mantle_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.usage_hourly TO mantle_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.quota_windows TO mantle_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.usage_limits TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.usage_limits")
    op.execute("DROP TABLE public.quota_windows")
    op.execute("DROP TABLE public.usage_hourly")
    op.execute("DROP TABLE public.usage_records")
