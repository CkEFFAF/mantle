"""Separate instance administration and allow authorized group writes."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

_PERSONAL_WRITE = """
    owner_kind = 'user'
    AND owner_id = NULLIF(pg_catalog.current_setting('mantle.user_id', true), '')::uuid
"""

_GROUP_WRITE = """
    owner_kind = 'group'
    AND public.mantle_can_read(owner_kind, owner_id)
    AND owner_id = ANY (
        NULLIF(pg_catalog.current_setting('mantle.group_write_ids', true), '')::uuid[]
    )
"""


def _set_scope_write_policies(predicate: str) -> None:
    op.execute(f"ALTER POLICY tenant_insert ON public.scopes WITH CHECK ({predicate})")
    op.execute(
        f"ALTER POLICY tenant_update ON public.scopes USING ({predicate}) WITH CHECK ({predicate})"
    )
    op.execute(f"ALTER POLICY tenant_delete ON public.scopes USING ({predicate})")


def upgrade() -> None:
    op.execute("CREATE SCHEMA admin")
    op.execute("REVOKE ALL ON SCHEMA admin FROM PUBLIC, mantle_app")
    op.execute(
        """
        CREATE TABLE admin.instance_settings (
          singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
          settings jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(settings) = 'object'),
          version integer NOT NULL DEFAULT 1 CHECK (version > 0)
        )
        """
    )
    op.execute("INSERT INTO admin.instance_settings DEFAULT VALUES")
    op.execute(
        """
        CREATE TABLE admin.invite_codes (
          id uuid PRIMARY KEY,
          code_hash bytea NOT NULL UNIQUE CHECK (octet_length(code_hash) = 32),
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          expires_at timestamptz NOT NULL CHECK (expires_at > created_at),
          used_at timestamptz CHECK (used_at >= created_at AND used_at < expires_at),
          revoked_at timestamptz CHECK (revoked_at >= created_at)
        )
        """
    )
    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA admin FROM PUBLIC, mantle_app")
    op.execute("GRANT USAGE ON SCHEMA admin TO mantle_backup")
    op.execute("GRANT SELECT ON admin.instance_settings, admin.invite_codes TO mantle_backup")
    _set_scope_write_policies(f"({_PERSONAL_WRITE}) OR ({_GROUP_WRITE})")


def downgrade() -> None:
    _set_scope_write_policies(_PERSONAL_WRITE)
    op.execute("DROP TABLE admin.invite_codes, admin.instance_settings")
    op.execute("DROP SCHEMA admin")
