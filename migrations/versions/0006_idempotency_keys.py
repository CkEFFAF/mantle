"""Persist replayable results in the same transaction as business writes."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

_ACCESS = """
    (
      owner_kind = 'user' AND owner_id =
        NULLIF(pg_catalog.current_setting('mantle.user_id', true), '')::uuid
    ) OR (
      owner_kind = 'global'
      AND NULLIF(pg_catalog.current_setting('mantle.user_id', true), '') IS NULL
      AND scope_key = NULLIF(pg_catalog.current_setting('mantle.idempotency_scope', true), '')
    )
"""


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.idempotency_keys (
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          scope_key text NOT NULL,
          key text NOT NULL CHECK (octet_length(key) BETWEEN 1 AND 128),
          request_hash bytea NOT NULL CHECK (octet_length(request_hash) = 32),
          expires_at timestamptz NOT NULL,
          status_code integer CHECK (status_code >= 200 AND status_code < 500),
          response jsonb,
          PRIMARY KEY (scope_key, key),
          CHECK ((status_code IS NULL) = (response IS NULL)),
          CHECK (
            (owner_kind = 'user' AND scope_key = 'user:' || owner_id::text)
            OR (owner_kind = 'global' AND scope_key COLLATE "C" ~ '^anon:[0-9a-f]{64}$')
          )
        )
        """
    )
    op.execute(
        "CREATE INDEX idempotency_keys_owner_expiry ON public.idempotency_keys (owner_id, expires_at)"
    )
    enable_tenant_rls("idempotency_keys")
    protect_owner("idempotency_keys")
    # Anonymous cache rows use a global owner marker, but never ordinary global-row visibility.
    op.execute(f"ALTER POLICY tenant ON public.idempotency_keys USING ({_ACCESS})")
    op.execute(f"ALTER POLICY tenant_insert ON public.idempotency_keys WITH CHECK ({_ACCESS})")
    op.execute(
        f"ALTER POLICY tenant_update ON public.idempotency_keys USING ({_ACCESS}) WITH CHECK ({_ACCESS})"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.idempotency_keys TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.idempotency_keys")
