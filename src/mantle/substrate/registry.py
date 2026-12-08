"""Registry of tenant-scoped queries that the isolation suite must cover."""

from collections.abc import Callable
from typing import Any, TypeVar

_Query = TypeVar("_Query", bound=Callable[..., Any])

TENANT_QUERY_MARKER = "__mantle_tenant_query__"
TENANT_QUERIES: dict[str, Callable[..., Any]] = {}


def tenant_query(query: _Query) -> _Query:
    """Register a repository method that reads or writes tenant data.

    The isolation suite fails if a registered query has no cross-tenant test case, and
    if a public method of a PostgreSQL repository is not registered.
    """
    TENANT_QUERIES[query.__qualname__] = query
    setattr(query, TENANT_QUERY_MARKER, True)
    return query
