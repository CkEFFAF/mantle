"""Temporary column privileges for forced-RLS backfills in 0085 and 0086.

DDL cannot parameterize an identifier. Keep complete grant and rollback statements
in a fixed list. Restore only grants added here, even on hardened installations
with a mix of existing table and column privileges.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from alembic import op
from sqlalchemy import text

from migrations.rls import maintenance

type Access = tuple[str, str, str, str, str]


@contextmanager
def backfill_access(entries: tuple[Access, ...]) -> Iterator[None]:
    bind = op.get_bind()
    added = []
    for table, privilege, column, grant, revoke in entries:
        check = (
            text("SELECT has_column_privilege('mantle_maintenance',:table,:column,:privilege)")
            if column
            else text("SELECT has_table_privilege('mantle_maintenance',:table,:privilege)")
        )
        if not bind.scalar(check, {"table": table, "privilege": privilege, "column": column}):
            op.execute(grant)
            added.append(revoke)
    with maintenance():
        yield
    for statement in added:
        op.execute(statement)


_MEMORY_ITEMS_SELECT_ID: Access = (
    "public.memory_items",
    "SELECT",
    "id",
    "GRANT SELECT(id) ON public.memory_items TO mantle_maintenance",
    "REVOKE SELECT(id) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_SELECT_CONTENT: Access = (
    "public.memory_items",
    "SELECT",
    "content",
    "GRANT SELECT(content) ON public.memory_items TO mantle_maintenance",
    "REVOKE SELECT(content) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_SELECT_SUMMARY: Access = (
    "public.memory_items",
    "SELECT",
    "summary",
    "GRANT SELECT(summary) ON public.memory_items TO mantle_maintenance",
    "REVOKE SELECT(summary) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_UPDATE_SENSITIVITY: Access = (
    "public.memory_items",
    "UPDATE",
    "sensitivity",
    "GRANT UPDATE(sensitivity) ON public.memory_items TO mantle_maintenance",
    "REVOKE UPDATE(sensitivity) ON public.memory_items FROM mantle_maintenance",
)

CLASSIFY = (
    _MEMORY_ITEMS_SELECT_ID,
    _MEMORY_ITEMS_SELECT_CONTENT,
    _MEMORY_ITEMS_SELECT_SUMMARY,
    _MEMORY_ITEMS_UPDATE_SENSITIVITY,
)

_MEMORY_ITEMS_SELECT_KIND: Access = (
    "public.memory_items",
    "SELECT",
    "kind",
    "GRANT SELECT(kind) ON public.memory_items TO mantle_maintenance",
    "REVOKE SELECT(kind) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_SELECT_STATUS: Access = (
    "public.memory_items",
    "SELECT",
    "status",
    "GRANT SELECT(status) ON public.memory_items TO mantle_maintenance",
    "REVOKE SELECT(status) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_UPDATE_KIND: Access = (
    "public.memory_items",
    "UPDATE",
    "kind",
    "GRANT UPDATE(kind) ON public.memory_items TO mantle_maintenance",
    "REVOKE UPDATE(kind) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_UPDATE_STATUS: Access = (
    "public.memory_items",
    "UPDATE",
    "status",
    "GRANT UPDATE(status) ON public.memory_items TO mantle_maintenance",
    "REVOKE UPDATE(status) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_SEARCH_TERMS_SELECT_OWNER_ID: Access = (
    "public.memory_search_terms",
    "SELECT",
    "owner_id",
    "GRANT SELECT(owner_id) ON public.memory_search_terms TO mantle_maintenance",
    "REVOKE SELECT(owner_id) ON public.memory_search_terms FROM mantle_maintenance",
)
_MEMORY_SEARCH_TERMS_SELECT_OWNER_KIND: Access = (
    "public.memory_search_terms",
    "SELECT",
    "owner_kind",
    "GRANT SELECT(owner_kind) ON public.memory_search_terms TO mantle_maintenance",
    "REVOKE SELECT(owner_kind) ON public.memory_search_terms FROM mantle_maintenance",
)
_MEMORY_SEARCH_TERMS_SELECT_MEMORY_ID: Access = (
    "public.memory_search_terms",
    "SELECT",
    "memory_id",
    "GRANT SELECT(memory_id) ON public.memory_search_terms TO mantle_maintenance",
    "REVOKE SELECT(memory_id) ON public.memory_search_terms FROM mantle_maintenance",
)
_MEMORY_SEARCH_TERMS_INSERT_OWNER_ID: Access = (
    "public.memory_search_terms",
    "INSERT",
    "owner_id",
    "GRANT INSERT(owner_id) ON public.memory_search_terms TO mantle_maintenance",
    "REVOKE INSERT(owner_id) ON public.memory_search_terms FROM mantle_maintenance",
)
_MEMORY_SEARCH_TERMS_INSERT_OWNER_KIND: Access = (
    "public.memory_search_terms",
    "INSERT",
    "owner_kind",
    "GRANT INSERT(owner_kind) ON public.memory_search_terms TO mantle_maintenance",
    "REVOKE INSERT(owner_kind) ON public.memory_search_terms FROM mantle_maintenance",
)
_MEMORY_SEARCH_TERMS_INSERT_MEMORY_ID: Access = (
    "public.memory_search_terms",
    "INSERT",
    "memory_id",
    "GRANT INSERT(memory_id) ON public.memory_search_terms TO mantle_maintenance",
    "REVOKE INSERT(memory_id) ON public.memory_search_terms FROM mantle_maintenance",
)
_MEMORY_SEARCH_TERMS_INSERT_TERM: Access = (
    "public.memory_search_terms",
    "INSERT",
    "term",
    "GRANT INSERT(term) ON public.memory_search_terms TO mantle_maintenance",
    "REVOKE INSERT(term) ON public.memory_search_terms FROM mantle_maintenance",
)
_MEMORY_SEARCH_TERMS_DELETE: Access = (
    "public.memory_search_terms",
    "DELETE",
    "",
    "GRANT DELETE ON public.memory_search_terms TO mantle_maintenance",
    "REVOKE DELETE ON public.memory_search_terms FROM mantle_maintenance",
)

ARCHIVE = (
    _MEMORY_ITEMS_SELECT_KIND,
    _MEMORY_ITEMS_SELECT_STATUS,
    _MEMORY_ITEMS_UPDATE_KIND,
    _MEMORY_ITEMS_UPDATE_STATUS,
    _MEMORY_SEARCH_TERMS_SELECT_OWNER_ID,
    _MEMORY_SEARCH_TERMS_SELECT_OWNER_KIND,
    _MEMORY_SEARCH_TERMS_SELECT_MEMORY_ID,
    _MEMORY_SEARCH_TERMS_INSERT_OWNER_ID,
    _MEMORY_SEARCH_TERMS_INSERT_OWNER_KIND,
    _MEMORY_SEARCH_TERMS_INSERT_MEMORY_ID,
    _MEMORY_SEARCH_TERMS_INSERT_TERM,
    _MEMORY_SEARCH_TERMS_DELETE,
)

_MEMORY_ITEMS_SELECT_OWNER_ID: Access = (
    "public.memory_items",
    "SELECT",
    "owner_id",
    "GRANT SELECT(owner_id) ON public.memory_items TO mantle_maintenance",
    "REVOKE SELECT(owner_id) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_SELECT_PROVENANCE: Access = (
    "public.memory_items",
    "SELECT",
    "provenance",
    "GRANT SELECT(provenance) ON public.memory_items TO mantle_maintenance",
    "REVOKE SELECT(provenance) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_SELECT_SCOPE_ID: Access = (
    "public.memory_items",
    "SELECT",
    "scope_id",
    "GRANT SELECT(scope_id) ON public.memory_items TO mantle_maintenance",
    "REVOKE SELECT(scope_id) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_SELECT_UPDATED_AT: Access = (
    "public.memory_items",
    "SELECT",
    "updated_at",
    "GRANT SELECT(updated_at) ON public.memory_items TO mantle_maintenance",
    "REVOKE SELECT(updated_at) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_SELECT_SENSITIVITY: Access = (
    "public.memory_items",
    "SELECT",
    "sensitivity",
    "GRANT SELECT(sensitivity) ON public.memory_items TO mantle_maintenance",
    "REVOKE SELECT(sensitivity) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_SELECT_VERSION: Access = (
    "public.memory_items",
    "SELECT",
    "version",
    "GRANT SELECT(version) ON public.memory_items TO mantle_maintenance",
    "REVOKE SELECT(version) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_UPDATE_VERSION: Access = (
    "public.memory_items",
    "UPDATE",
    "version",
    "GRANT UPDATE(version) ON public.memory_items TO mantle_maintenance",
    "REVOKE UPDATE(version) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_UPDATE_CONTENT: Access = (
    "public.memory_items",
    "UPDATE",
    "content",
    "GRANT UPDATE(content) ON public.memory_items TO mantle_maintenance",
    "REVOKE UPDATE(content) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_UPDATE_UPDATED_AT: Access = (
    "public.memory_items",
    "UPDATE",
    "updated_at",
    "GRANT UPDATE(updated_at) ON public.memory_items TO mantle_maintenance",
    "REVOKE UPDATE(updated_at) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_READ_GRANTS_SELECT_OWNER_ID: Access = (
    "public.memory_read_grants",
    "SELECT",
    "owner_id",
    "GRANT SELECT(owner_id) ON public.memory_read_grants TO mantle_maintenance",
    "REVOKE SELECT(owner_id) ON public.memory_read_grants FROM mantle_maintenance",
)
_MEMORY_READ_GRANTS_SELECT_OWNER_KIND: Access = (
    "public.memory_read_grants",
    "SELECT",
    "owner_kind",
    "GRANT SELECT(owner_kind) ON public.memory_read_grants TO mantle_maintenance",
    "REVOKE SELECT(owner_kind) ON public.memory_read_grants FROM mantle_maintenance",
)
_MEMORY_READ_GRANTS_SELECT_MEMORY_ID: Access = (
    "public.memory_read_grants",
    "SELECT",
    "memory_id",
    "GRANT SELECT(memory_id) ON public.memory_read_grants TO mantle_maintenance",
    "REVOKE SELECT(memory_id) ON public.memory_read_grants FROM mantle_maintenance",
)
_MEMORY_READ_GRANTS_DELETE: Access = (
    "public.memory_read_grants",
    "DELETE",
    "",
    "GRANT DELETE ON public.memory_read_grants TO mantle_maintenance",
    "REVOKE DELETE ON public.memory_read_grants FROM mantle_maintenance",
)

WITHDRAW = (
    _MEMORY_ITEMS_SELECT_OWNER_ID,
    _MEMORY_ITEMS_SELECT_KIND,
    _MEMORY_ITEMS_SELECT_PROVENANCE,
    _MEMORY_ITEMS_SELECT_STATUS,
    _MEMORY_ITEMS_SELECT_SCOPE_ID,
    _MEMORY_ITEMS_SELECT_UPDATED_AT,
    _MEMORY_ITEMS_SELECT_SENSITIVITY,
    _MEMORY_ITEMS_SELECT_VERSION,
    _MEMORY_ITEMS_SELECT_CONTENT,
    _MEMORY_ITEMS_UPDATE_STATUS,
    _MEMORY_ITEMS_UPDATE_VERSION,
    _MEMORY_ITEMS_UPDATE_CONTENT,
    _MEMORY_ITEMS_UPDATE_UPDATED_AT,
    _MEMORY_ITEMS_UPDATE_SENSITIVITY,
    _MEMORY_READ_GRANTS_SELECT_OWNER_ID,
    _MEMORY_READ_GRANTS_SELECT_OWNER_KIND,
    _MEMORY_READ_GRANTS_SELECT_MEMORY_ID,
    _MEMORY_READ_GRANTS_DELETE,
    _MEMORY_SEARCH_TERMS_SELECT_OWNER_ID,
    _MEMORY_SEARCH_TERMS_SELECT_OWNER_KIND,
    _MEMORY_SEARCH_TERMS_SELECT_MEMORY_ID,
    _MEMORY_SEARCH_TERMS_INSERT_OWNER_ID,
    _MEMORY_SEARCH_TERMS_INSERT_OWNER_KIND,
    _MEMORY_SEARCH_TERMS_INSERT_MEMORY_ID,
    _MEMORY_SEARCH_TERMS_INSERT_TERM,
    _MEMORY_SEARCH_TERMS_DELETE,
)

_LEARN_NODES_SELECT_ID: Access = (
    "public.learn_nodes",
    "SELECT",
    "id",
    "GRANT SELECT(id) ON public.learn_nodes TO mantle_maintenance",
    "REVOKE SELECT(id) ON public.learn_nodes FROM mantle_maintenance",
)
_LEARN_NODES_SELECT_LABEL: Access = (
    "public.learn_nodes",
    "SELECT",
    "label",
    "GRANT SELECT(label) ON public.learn_nodes TO mantle_maintenance",
    "REVOKE SELECT(label) ON public.learn_nodes FROM mantle_maintenance",
)
_LEARN_NODES_SELECT_SENSE: Access = (
    "public.learn_nodes",
    "SELECT",
    "sense",
    "GRANT SELECT(sense) ON public.learn_nodes TO mantle_maintenance",
    "REVOKE SELECT(sense) ON public.learn_nodes FROM mantle_maintenance",
)
_LEARN_NODES_SELECT_GIST: Access = (
    "public.learn_nodes",
    "SELECT",
    "gist",
    "GRANT SELECT(gist) ON public.learn_nodes TO mantle_maintenance",
    "REVOKE SELECT(gist) ON public.learn_nodes FROM mantle_maintenance",
)
_LEARN_NODES_SELECT_UPDATED_AT: Access = (
    "public.learn_nodes",
    "SELECT",
    "updated_at",
    "GRANT SELECT(updated_at) ON public.learn_nodes TO mantle_maintenance",
    "REVOKE SELECT(updated_at) ON public.learn_nodes FROM mantle_maintenance",
)
_LEARN_NODES_SELECT_OWNER_ID: Access = (
    "public.learn_nodes",
    "SELECT",
    "owner_id",
    "GRANT SELECT(owner_id) ON public.learn_nodes TO mantle_maintenance",
    "REVOKE SELECT(owner_id) ON public.learn_nodes FROM mantle_maintenance",
)
_LEARN_NODES_SELECT_OWNER_KIND: Access = (
    "public.learn_nodes",
    "SELECT",
    "owner_kind",
    "GRANT SELECT(owner_kind) ON public.learn_nodes TO mantle_maintenance",
    "REVOKE SELECT(owner_kind) ON public.learn_nodes FROM mantle_maintenance",
)
_LEARN_NODES_SELECT_KNOWLEDGE_SUPPRESSED: Access = (
    "public.learn_nodes",
    "SELECT",
    "knowledge_suppressed",
    "GRANT SELECT(knowledge_suppressed) ON public.learn_nodes TO mantle_maintenance",
    "REVOKE SELECT(knowledge_suppressed) ON public.learn_nodes FROM mantle_maintenance",
)
_LEARN_MEMBERSHIPS_SELECT_OWNER_ID: Access = (
    "public.learn_memberships",
    "SELECT",
    "owner_id",
    "GRANT SELECT(owner_id) ON public.learn_memberships TO mantle_maintenance",
    "REVOKE SELECT(owner_id) ON public.learn_memberships FROM mantle_maintenance",
)
_LEARN_MEMBERSHIPS_SELECT_OWNER_KIND: Access = (
    "public.learn_memberships",
    "SELECT",
    "owner_kind",
    "GRANT SELECT(owner_kind) ON public.learn_memberships TO mantle_maintenance",
    "REVOKE SELECT(owner_kind) ON public.learn_memberships FROM mantle_maintenance",
)
_LEARN_MEMBERSHIPS_SELECT_SPACE_ID: Access = (
    "public.learn_memberships",
    "SELECT",
    "space_id",
    "GRANT SELECT(space_id) ON public.learn_memberships TO mantle_maintenance",
    "REVOKE SELECT(space_id) ON public.learn_memberships FROM mantle_maintenance",
)
_LEARN_MEMBERSHIPS_SELECT_NODE_ID: Access = (
    "public.learn_memberships",
    "SELECT",
    "node_id",
    "GRANT SELECT(node_id) ON public.learn_memberships TO mantle_maintenance",
    "REVOKE SELECT(node_id) ON public.learn_memberships FROM mantle_maintenance",
)
_LEARN_MEMBERSHIPS_SELECT_STATE: Access = (
    "public.learn_memberships",
    "SELECT",
    "state",
    "GRANT SELECT(state) ON public.learn_memberships TO mantle_maintenance",
    "REVOKE SELECT(state) ON public.learn_memberships FROM mantle_maintenance",
)
_LEARN_LINKS_SELECT_OWNER_ID: Access = (
    "public.learn_links",
    "SELECT",
    "owner_id",
    "GRANT SELECT(owner_id) ON public.learn_links TO mantle_maintenance",
    "REVOKE SELECT(owner_id) ON public.learn_links FROM mantle_maintenance",
)
_LEARN_LINKS_SELECT_OWNER_KIND: Access = (
    "public.learn_links",
    "SELECT",
    "owner_kind",
    "GRANT SELECT(owner_kind) ON public.learn_links TO mantle_maintenance",
    "REVOKE SELECT(owner_kind) ON public.learn_links FROM mantle_maintenance",
)
_LEARN_LINKS_SELECT_ID: Access = (
    "public.learn_links",
    "SELECT",
    "id",
    "GRANT SELECT(id) ON public.learn_links TO mantle_maintenance",
    "REVOKE SELECT(id) ON public.learn_links FROM mantle_maintenance",
)
_LEARN_LINKS_SELECT_SRC: Access = (
    "public.learn_links",
    "SELECT",
    "src",
    "GRANT SELECT(src) ON public.learn_links TO mantle_maintenance",
    "REVOKE SELECT(src) ON public.learn_links FROM mantle_maintenance",
)
_LEARN_LINKS_SELECT_DST: Access = (
    "public.learn_links",
    "SELECT",
    "dst",
    "GRANT SELECT(dst) ON public.learn_links TO mantle_maintenance",
    "REVOKE SELECT(dst) ON public.learn_links FROM mantle_maintenance",
)
_LEARN_LINKS_SELECT_TYPE: Access = (
    "public.learn_links",
    "SELECT",
    "type",
    "GRANT SELECT(type) ON public.learn_links TO mantle_maintenance",
    "REVOKE SELECT(type) ON public.learn_links FROM mantle_maintenance",
)
_LEARN_LINKS_SELECT_VERIFIED: Access = (
    "public.learn_links",
    "SELECT",
    "verified",
    "GRANT SELECT(verified) ON public.learn_links TO mantle_maintenance",
    "REVOKE SELECT(verified) ON public.learn_links FROM mantle_maintenance",
)
_LEARN_LINKS_SELECT_STATUS: Access = (
    "public.learn_links",
    "SELECT",
    "status",
    "GRANT SELECT(status) ON public.learn_links TO mantle_maintenance",
    "REVOKE SELECT(status) ON public.learn_links FROM mantle_maintenance",
)
_LEARN_LINKS_SELECT_UPDATED_AT: Access = (
    "public.learn_links",
    "SELECT",
    "updated_at",
    "GRANT SELECT(updated_at) ON public.learn_links TO mantle_maintenance",
    "REVOKE SELECT(updated_at) ON public.learn_links FROM mantle_maintenance",
)
_SCOPES_SELECT_OWNER_ID: Access = (
    "public.scopes",
    "SELECT",
    "owner_id",
    "GRANT SELECT(owner_id) ON public.scopes TO mantle_maintenance",
    "REVOKE SELECT(owner_id) ON public.scopes FROM mantle_maintenance",
)
_SCOPES_SELECT_OWNER_KIND: Access = (
    "public.scopes",
    "SELECT",
    "owner_kind",
    "GRANT SELECT(owner_kind) ON public.scopes TO mantle_maintenance",
    "REVOKE SELECT(owner_kind) ON public.scopes FROM mantle_maintenance",
)
_SCOPES_SELECT_ID: Access = (
    "public.scopes",
    "SELECT",
    "id",
    "GRANT SELECT(id) ON public.scopes TO mantle_maintenance",
    "REVOKE SELECT(id) ON public.scopes FROM mantle_maintenance",
)
_MEMORY_ITEMS_INSERT_OWNER_ID: Access = (
    "public.memory_items",
    "INSERT",
    "owner_id",
    "GRANT INSERT(owner_id) ON public.memory_items TO mantle_maintenance",
    "REVOKE INSERT(owner_id) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_INSERT_OWNER_KIND: Access = (
    "public.memory_items",
    "INSERT",
    "owner_kind",
    "GRANT INSERT(owner_kind) ON public.memory_items TO mantle_maintenance",
    "REVOKE INSERT(owner_kind) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_INSERT_ID: Access = (
    "public.memory_items",
    "INSERT",
    "id",
    "GRANT INSERT(id) ON public.memory_items TO mantle_maintenance",
    "REVOKE INSERT(id) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_INSERT_SCOPE_ID: Access = (
    "public.memory_items",
    "INSERT",
    "scope_id",
    "GRANT INSERT(scope_id) ON public.memory_items TO mantle_maintenance",
    "REVOKE INSERT(scope_id) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_INSERT_KIND: Access = (
    "public.memory_items",
    "INSERT",
    "kind",
    "GRANT INSERT(kind) ON public.memory_items TO mantle_maintenance",
    "REVOKE INSERT(kind) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_INSERT_CONTENT: Access = (
    "public.memory_items",
    "INSERT",
    "content",
    "GRANT INSERT(content) ON public.memory_items TO mantle_maintenance",
    "REVOKE INSERT(content) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_INSERT_TRUST: Access = (
    "public.memory_items",
    "INSERT",
    "trust",
    "GRANT INSERT(trust) ON public.memory_items TO mantle_maintenance",
    "REVOKE INSERT(trust) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_INSERT_PROVENANCE: Access = (
    "public.memory_items",
    "INSERT",
    "provenance",
    "GRANT INSERT(provenance) ON public.memory_items TO mantle_maintenance",
    "REVOKE INSERT(provenance) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_INSERT_TIER: Access = (
    "public.memory_items",
    "INSERT",
    "tier",
    "GRANT INSERT(tier) ON public.memory_items TO mantle_maintenance",
    "REVOKE INSERT(tier) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_INSERT_CREATED_AT: Access = (
    "public.memory_items",
    "INSERT",
    "created_at",
    "GRANT INSERT(created_at) ON public.memory_items TO mantle_maintenance",
    "REVOKE INSERT(created_at) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_INSERT_UPDATED_AT: Access = (
    "public.memory_items",
    "INSERT",
    "updated_at",
    "GRANT INSERT(updated_at) ON public.memory_items TO mantle_maintenance",
    "REVOKE INSERT(updated_at) ON public.memory_items FROM mantle_maintenance",
)
_MEMORY_ITEMS_INSERT_SENSITIVITY: Access = (
    "public.memory_items",
    "INSERT",
    "sensitivity",
    "GRANT INSERT(sensitivity) ON public.memory_items TO mantle_maintenance",
    "REVOKE INSERT(sensitivity) ON public.memory_items FROM mantle_maintenance",
)

PROJECT = (
    _LEARN_NODES_SELECT_ID,
    _LEARN_NODES_SELECT_LABEL,
    _LEARN_NODES_SELECT_SENSE,
    _LEARN_NODES_SELECT_GIST,
    _LEARN_NODES_SELECT_UPDATED_AT,
    _LEARN_NODES_SELECT_OWNER_ID,
    _LEARN_NODES_SELECT_OWNER_KIND,
    _LEARN_NODES_SELECT_KNOWLEDGE_SUPPRESSED,
    _LEARN_MEMBERSHIPS_SELECT_OWNER_ID,
    _LEARN_MEMBERSHIPS_SELECT_OWNER_KIND,
    _LEARN_MEMBERSHIPS_SELECT_SPACE_ID,
    _LEARN_MEMBERSHIPS_SELECT_NODE_ID,
    _LEARN_MEMBERSHIPS_SELECT_STATE,
    _LEARN_LINKS_SELECT_OWNER_ID,
    _LEARN_LINKS_SELECT_OWNER_KIND,
    _LEARN_LINKS_SELECT_ID,
    _LEARN_LINKS_SELECT_SRC,
    _LEARN_LINKS_SELECT_DST,
    _LEARN_LINKS_SELECT_TYPE,
    _LEARN_LINKS_SELECT_VERIFIED,
    _LEARN_LINKS_SELECT_STATUS,
    _LEARN_LINKS_SELECT_UPDATED_AT,
    _SCOPES_SELECT_OWNER_ID,
    _SCOPES_SELECT_OWNER_KIND,
    _SCOPES_SELECT_ID,
    _MEMORY_ITEMS_INSERT_OWNER_ID,
    _MEMORY_ITEMS_INSERT_OWNER_KIND,
    _MEMORY_ITEMS_INSERT_ID,
    _MEMORY_ITEMS_INSERT_SCOPE_ID,
    _MEMORY_ITEMS_INSERT_KIND,
    _MEMORY_ITEMS_INSERT_CONTENT,
    _MEMORY_ITEMS_INSERT_TRUST,
    _MEMORY_ITEMS_INSERT_PROVENANCE,
    _MEMORY_ITEMS_INSERT_TIER,
    _MEMORY_ITEMS_INSERT_CREATED_AT,
    _MEMORY_ITEMS_INSERT_UPDATED_AT,
    _MEMORY_ITEMS_INSERT_SENSITIVITY,
)
