"""Apply the tenant policy each time a migration creates a tenant table."""

import re

from alembic import op


def enable_tenant_rls(table: str) -> None:
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", table):
        raise ValueError("Expected a single PostgreSQL table name")

    relation = f'public."{table}"'
    personal_owner = (
        "owner_kind = 'user' AND owner_id = "
        "nullif(current_setting('mantle.user_id', true), '')::uuid"
    )
    op.execute(f"ALTER TABLE {relation} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {relation} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant ON {relation} FOR SELECT TO mantle_app "
        "USING (public.mantle_can_read(owner_kind, owner_id))"
    )
    op.execute(
        f"CREATE POLICY tenant_insert ON {relation} FOR INSERT TO mantle_app "
        f"WITH CHECK ({personal_owner})"
    )
    op.execute(
        f"CREATE POLICY tenant_update ON {relation} FOR UPDATE TO mantle_app "
        f"USING ({personal_owner}) WITH CHECK ({personal_owner})"
    )
    op.execute(
        f"CREATE POLICY tenant_delete ON {relation} FOR DELETE TO mantle_app "
        f"USING ({personal_owner})"
    )
