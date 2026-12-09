"""Tenant policies and maintenance access shared by every migration."""

import re
from collections.abc import Iterator
from contextlib import contextmanager

from alembic import op

GLOBAL_OWNER_ID = "00000000-0000-0000-0000-000000000000"
_IDENTIFIER = re.compile(r"[a-z][a-z0-9_]{0,62}")


def _identifier(name: str) -> str:
    if not _IDENTIFIER.fullmatch(name):
        raise ValueError("Expected a single lowercase PostgreSQL identifier")
    return name


def enable_tenant_rls(table: str) -> None:
    """Force row-level security with the tenant policies on a new table.

    Global rows must use the nil owner id so every branch of the read policy compares
    ``owner_id`` and the planner can serve tenant filters from the ``owner_id`` index.
    """
    name = _identifier(table)
    relation = f'public."{name}"'
    personal_owner = (
        "owner_kind = 'user' AND owner_id = "
        "NULLIF(pg_catalog.current_setting('mantle.user_id', true), '')::uuid"
    )
    op.execute(
        f"ALTER TABLE {relation} ADD CONSTRAINT {name}_global_owner_check "
        f"CHECK (owner_kind <> 'global' OR owner_id = '{GLOBAL_OWNER_ID}'::uuid)"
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


@contextmanager
def maintenance() -> Iterator[None]:
    """Run data changes across every tenant inside the current migration transaction.

    ``mantle_owner`` is subject to forced row-level security like every other role, so
    a data migration run as the owner sees no rows. ``mantle_maintenance`` bypasses
    row-level security and is only reachable through ``SET ROLE`` from the owner.
    """
    op.execute("SET LOCAL ROLE mantle_maintenance")
    try:
        yield
    finally:
        op.execute("RESET ROLE")


def protect_owner(table: str) -> None:
    """Make a tenant row's owner immutable for the application.

    The write policies check the old and the new row separately, so without this an
    editor could move a group's row to their own account in one UPDATE. Only data
    migrations running as mantle_maintenance may change an owner. Every tenant table
    created after revision 0003 calls this together with enable_tenant_rls().
    """
    name = _identifier(table)
    op.execute(
        f"CREATE TRIGGER {name}_owner_immutable BEFORE UPDATE OF owner_kind, owner_id "
        f'ON public."{name}" FOR EACH ROW EXECUTE FUNCTION public.mantle_owner_immutable()'
    )


def allow_group_writes(table: str) -> None:
    """Let members in ``mantle.group_write_ids`` write a table's group-owned rows.

    ``enable_tenant_rls`` admits only personal writes. Tables whose rows may belong to a
    group (as scopes do since revision 0002) call this after it.
    """
    name = _identifier(table)
    relation = f'public."{name}"'
    writer = (
        "(owner_kind = 'user' AND owner_id = "
        "NULLIF(pg_catalog.current_setting('mantle.user_id', true), '')::uuid) "
        "OR (owner_kind = 'group' AND public.mantle_can_read(owner_kind, owner_id) "
        "AND owner_id = ANY (NULLIF(pg_catalog.current_setting('mantle.group_write_ids', true), "
        "'')::uuid[]))"
    )
    op.execute(f"ALTER POLICY tenant_insert ON {relation} WITH CHECK ({writer})")
    op.execute(f"ALTER POLICY tenant_update ON {relation} USING ({writer}) WITH CHECK ({writer})")
    op.execute(f"ALTER POLICY tenant_delete ON {relation} USING ({writer})")
