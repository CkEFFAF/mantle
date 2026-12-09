"""Add model provider accounts, the model catalog and per-user model choices.

User accounts are tenant rows. Instance accounts, offered by administrators to chosen
users, live in the admin schema: their rows are visible only through functions that
check the account's allow list, so a user never sees another user's access.
"""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None

_ADAPTERS = "('openai_compat', 'openai', 'deepseek', 'opencode_go', 'anthropic')"
_FUNCTIONS = (
    "instance_accounts(uuid, uuid[])",
    "instance_credential(uuid, uuid, uuid[])",
    "list_instance_accounts()",
    "put_instance_account(uuid, text, text, text, bytea, text, text, jsonb, timestamptz)",
    "update_instance_account(uuid, text, text, bytea, text, text, jsonb, timestamptz)",
    "delete_instance_account(uuid)",
    "set_instance_status(uuid, text, timestamptz)",
    "list_models()",
    "upsert_model(text, text, jsonb, jsonb, timestamptz)",
)


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE public.provider_accounts (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          adapter text NOT NULL CHECK (adapter IN {_ADAPTERS}),
          label text NOT NULL CHECK (pg_catalog.char_length(label) BETWEEN 1 AND 80),
          base_url text CHECK (base_url ~ '^https?://' AND pg_catalog.char_length(base_url) <= 512),
          credential_ciphertext bytea NOT NULL,
          credential_kid text NOT NULL,
          masked_hint text NOT NULL CHECK (pg_catalog.char_length(masked_hint) <= 32),
          allowed jsonb NOT NULL DEFAULT '{{}}' CHECK (pg_catalog.jsonb_typeof(allowed) = 'object'),
          status text NOT NULL DEFAULT 'unchecked'
            CHECK (status IN ('unchecked', 'ok', 'invalid', 'unreachable')),
          last_checked_at timestamptz,
          version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          CONSTRAINT provider_accounts_owner_key UNIQUE (id, owner_kind, owner_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX provider_accounts_owner_idx ON public.provider_accounts (owner_id, adapter)"
    )
    enable_tenant_rls("provider_accounts")
    protect_owner("provider_accounts")
    op.execute(
        """
        CREATE TABLE public.model_enablement (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          account_id uuid NOT NULL,
          model text NOT NULL CHECK (pg_catalog.char_length(model) BETWEEN 1 AND 128),
          enabled boolean NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, account_id, model)
        )
        """
    )
    enable_tenant_rls("model_enablement")
    protect_owner("model_enablement")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.provider_accounts TO mantle_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.model_enablement TO mantle_app")

    op.execute(
        f"""
        CREATE TABLE admin.provider_accounts (
          id uuid PRIMARY KEY,
          adapter text NOT NULL CHECK (adapter IN {_ADAPTERS}),
          label text NOT NULL CHECK (pg_catalog.char_length(label) BETWEEN 1 AND 80),
          base_url text CHECK (base_url ~ '^https?://' AND pg_catalog.char_length(base_url) <= 512),
          credential_ciphertext bytea NOT NULL,
          credential_kid text NOT NULL,
          masked_hint text NOT NULL,
          allowed jsonb NOT NULL DEFAULT '{{"users": [], "groups": [], "everyone": false}}'
            CHECK (pg_catalog.jsonb_typeof(allowed) = 'object'),
          status text NOT NULL DEFAULT 'unchecked'
            CHECK (status IN ('unchecked', 'ok', 'invalid', 'unreachable')),
          last_checked_at timestamptz,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE TABLE admin.models (
          adapter text NOT NULL,
          model text NOT NULL CHECK (pg_catalog.char_length(model) BETWEEN 1 AND 128),
          info jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(info) = 'object'),
          prices jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(prices) = 'array'),
          refreshed_at timestamptz NOT NULL,
          PRIMARY KEY (adapter, model)
        )
        """
    )
    op.execute("REVOKE ALL ON admin.provider_accounts, admin.models FROM PUBLIC, mantle_app")
    op.execute("GRANT SELECT ON admin.provider_accounts, admin.models TO mantle_backup")
    allowed = """(
            (a.allowed ->> 'everyone')::boolean IS TRUE
            OR a.allowed -> 'users' ? p_user::text
            OR EXISTS (SELECT 1 FROM pg_catalog.unnest(p_groups) AS g(id)
                       WHERE a.allowed -> 'groups' ? g.id::text)
          )"""
    op.execute(
        f"""
        CREATE FUNCTION admin.instance_accounts(p_user uuid, p_groups uuid[])
        RETURNS TABLE (id uuid, adapter text, label text, base_url text, masked_hint text,
                       status text, last_checked_at timestamptz, updated_at timestamptz)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          SELECT a.id, a.adapter, a.label, a.base_url, a.masked_hint, a.status,
                 a.last_checked_at, a.updated_at
          FROM admin.provider_accounts AS a
          WHERE p_user IS NOT NULL AND {allowed}
          ORDER BY a.label, a.id
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION admin.instance_credential(p_account uuid, p_user uuid, p_groups uuid[])
        RETURNS TABLE (adapter text, base_url text, credential_ciphertext bytea,
                       credential_kid text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          SELECT a.adapter, a.base_url, a.credential_ciphertext, a.credential_kid
          FROM admin.provider_accounts AS a
          WHERE a.id = p_account AND p_user IS NOT NULL AND {allowed}
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION admin.list_instance_accounts()
        RETURNS TABLE (id uuid, adapter text, label text, base_url text, masked_hint text,
                       allowed jsonb, status text, last_checked_at timestamptz,
                       created_at timestamptz, updated_at timestamptz)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          SELECT id, adapter, label, base_url, masked_hint, allowed, status, last_checked_at,
                 created_at, updated_at
          FROM admin.provider_accounts ORDER BY label, id
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION admin.put_instance_account(
          p_id uuid, p_adapter text, p_label text, p_base_url text, p_ciphertext bytea,
          p_kid text, p_hint text, p_allowed jsonb, p_now timestamptz
        ) RETURNS void
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          INSERT INTO admin.provider_accounts (
            id, adapter, label, base_url, credential_ciphertext, credential_kid, masked_hint,
            allowed, created_at, updated_at
          ) VALUES (p_id, p_adapter, p_label, p_base_url, p_ciphertext, p_kid, p_hint,
                    p_allowed, p_now, p_now)
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION admin.update_instance_account(
          p_id uuid, p_label text, p_base_url text, p_ciphertext bytea, p_kid text,
          p_hint text, p_allowed jsonb, p_now timestamptz
        ) RETURNS boolean
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          WITH changed AS (
            UPDATE admin.provider_accounts SET
              label = COALESCE(p_label, label),
              base_url = COALESCE(p_base_url, base_url),
              credential_ciphertext = COALESCE(p_ciphertext, credential_ciphertext),
              credential_kid = COALESCE(p_kid, credential_kid),
              masked_hint = COALESCE(p_hint, masked_hint),
              allowed = COALESCE(p_allowed, allowed),
              status = CASE WHEN p_ciphertext IS NULL THEN status ELSE 'unchecked' END,
              updated_at = p_now
            WHERE id = p_id RETURNING id
          )
          SELECT EXISTS (SELECT 1 FROM changed)
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION admin.delete_instance_account(p_id uuid) RETURNS boolean
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          WITH gone AS (DELETE FROM admin.provider_accounts WHERE id = p_id RETURNING id)
          SELECT EXISTS (SELECT 1 FROM gone)
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION admin.set_instance_status(p_id uuid, p_status text, p_now timestamptz)
        RETURNS void
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          UPDATE admin.provider_accounts SET status = p_status, last_checked_at = p_now
          WHERE id = p_id
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION admin.list_models()
        RETURNS TABLE (adapter text, model text, info jsonb, prices jsonb, refreshed_at timestamptz)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          SELECT adapter, model, info, prices, refreshed_at FROM admin.models
          ORDER BY adapter, model
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION admin.upsert_model(
          p_adapter text, p_model text, p_info jsonb, p_prices jsonb, p_now timestamptz
        ) RETURNS void
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          INSERT INTO admin.models (adapter, model, info, prices, refreshed_at)
          VALUES (p_adapter, p_model, p_info, p_prices, p_now)
          ON CONFLICT (adapter, model) DO UPDATE SET
            info = EXCLUDED.info, prices = EXCLUDED.prices, refreshed_at = EXCLUDED.refreshed_at
        $$
        """
    )
    for signature in _FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION admin.{signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION admin.{signature} TO mantle_app")


def downgrade() -> None:
    for signature in _FUNCTIONS:
        op.execute(f"DROP FUNCTION admin.{signature}")
    op.execute("DROP TABLE admin.models")
    op.execute("DROP TABLE admin.provider_accounts")
    op.execute("DROP TABLE public.model_enablement")
    op.execute("DROP TABLE public.provider_accounts")
