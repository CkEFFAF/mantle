"""Accounts, sessions, credentials and sign-in throttling in the auth schema.

These tables are read before anyone has signed in, so they cannot use tenant row-level
security. The application gets exactly the privileges listed in GRANTS, and only
mantle.substrate.auth may reference the schema (enforced by a source scan test).
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

TABLES = (
    """
    CREATE TABLE auth.users (
      id uuid PRIMARY KEY,
      username public.citext NOT NULL UNIQUE
        CHECK (username::text ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{2,31}$'),
      email public.citext NOT NULL UNIQUE CHECK (length(email::text) BETWEEN 3 AND 254),
      password_hash text NOT NULL,
      status text NOT NULL CHECK (status IN (
        'pending_verification', 'pending_approval', 'active', 'suspended', 'deleted')),
      is_admin boolean NOT NULL DEFAULT false,
      email_verified_at timestamptz,
      approved_at timestamptz,
      failed_logins integer NOT NULL DEFAULT 0 CHECK (failed_logins >= 0),
      locked_until timestamptz,
      mfa_enabled boolean NOT NULL DEFAULT false,
      created_at timestamptz NOT NULL DEFAULT now(),
      updated_at timestamptz NOT NULL DEFAULT now(),
      deleted_at timestamptz
    )
    """,
    """
    CREATE TABLE auth.login_sessions (
      id uuid PRIMARY KEY,
      user_id uuid NOT NULL REFERENCES auth.users ON DELETE CASCADE,
      token_hash bytea NOT NULL UNIQUE CHECK (octet_length(token_hash) = 32),
      csrf_hash bytea NOT NULL CHECK (octet_length(csrf_hash) = 32),
      created_at timestamptz NOT NULL,
      last_seen_at timestamptz NOT NULL,
      idle_expires_at timestamptz NOT NULL,
      absolute_expires_at timestamptz NOT NULL,
      step_up_at timestamptz,
      mfa_pending boolean NOT NULL DEFAULT false,
      revoked_at timestamptz,
      user_agent text CHECK (length(user_agent) <= 512),
      client_ip inet
    )
    """,
    "CREATE INDEX login_sessions_user_idx ON auth.login_sessions (user_id, last_seen_at DESC)",
    """
    CREATE TABLE auth.credentials (
      id uuid PRIMARY KEY,
      user_id uuid NOT NULL REFERENCES auth.users ON DELETE CASCADE,
      kind text NOT NULL CHECK (kind IN ('totp', 'passkey', 'recovery_code')),
      label text CHECK (length(label) <= 100),
      secret bytea,
      key_version text,
      public_data jsonb NOT NULL DEFAULT '{}',
      created_at timestamptz NOT NULL,
      confirmed_at timestamptz,
      last_used_at timestamptz,
      used_at timestamptz
    )
    """,
    "CREATE INDEX credentials_user_kind_idx ON auth.credentials (user_id, kind)",
    """
    CREATE TABLE auth.one_time_tokens (
      id uuid PRIMARY KEY,
      user_id uuid NOT NULL REFERENCES auth.users ON DELETE CASCADE,
      purpose text NOT NULL CHECK (purpose IN ('verify_email', 'reset_password')),
      token_hash bytea NOT NULL UNIQUE CHECK (octet_length(token_hash) = 32),
      created_at timestamptz NOT NULL,
      expires_at timestamptz NOT NULL CHECK (expires_at > created_at),
      used_at timestamptz
    )
    """,
    "CREATE INDEX one_time_tokens_user_idx ON auth.one_time_tokens (user_id, purpose)",
    """
    CREATE TABLE auth.slider_challenges (
      id uuid PRIMARY KEY,
      binding_hash bytea NOT NULL CHECK (octet_length(binding_hash) = 32),
      gap_x integer NOT NULL CHECK (gap_x BETWEEN 0 AND 1000),
      created_at timestamptz NOT NULL,
      expires_at timestamptz NOT NULL CHECK (expires_at > created_at),
      attempted_at timestamptz,
      passed boolean,
      verdict text CHECK (length(verdict) <= 64)
    )
    """,
    "CREATE INDEX slider_challenges_expiry_idx ON auth.slider_challenges (expires_at)",
    """
    CREATE TABLE auth.rate_buckets (
      key text NOT NULL CHECK (length(key) <= 200),
      window_start timestamptz NOT NULL,
      hits integer NOT NULL CHECK (hits > 0),
      PRIMARY KEY (key, window_start)
    )
    """,
)

GRANTS = {
    "users": "SELECT, INSERT, UPDATE",
    "login_sessions": "SELECT, INSERT, UPDATE",
    "credentials": "SELECT, INSERT, UPDATE, DELETE",
    "one_time_tokens": "SELECT, INSERT, UPDATE",
    "slider_challenges": "SELECT, INSERT, UPDATE, DELETE",
    "rate_buckets": "SELECT, INSERT, UPDATE, DELETE",
}


def upgrade() -> None:
    op.execute("CREATE SCHEMA auth")
    op.execute("REVOKE ALL ON SCHEMA auth FROM PUBLIC")
    for statement in TABLES:
        op.execute(statement)
    op.execute("GRANT USAGE ON SCHEMA auth TO mantle_app, mantle_maintenance, mantle_backup")
    for table, privileges in GRANTS.items():
        op.execute(f"GRANT {privileges} ON auth.{table} TO mantle_app")
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON auth.{table} TO mantle_maintenance")
        op.execute(f"GRANT SELECT ON auth.{table} TO mantle_backup")


def downgrade() -> None:
    op.execute("DROP SCHEMA auth CASCADE")
