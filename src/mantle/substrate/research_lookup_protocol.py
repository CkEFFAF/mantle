"""Small, untrusted research projections. No commands, configuration or file access."""

import re
from dataclasses import dataclass, field, replace
from typing import Protocol
from uuid import UUID

from mantle.core.redaction import redact_text
from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork
from .research_protocol import InvalidResearch, ResearchNotFound, check_scope

SEARCH_KINDS = ("idea", "variant", "finding", "claim", "doc", "paper")
LINK_KINDS = (*SEARCH_KINDS, "run", "baseline", "board", "snapshot", "report", "queue_item")
LIMIT = 30
# Also used by PostgreSQL before searching, so the query cannot probe a hidden field.
PRIVATE = (
    r"[/\\]|(password|passwd|token|secret|authorization|cookie|credential|api[-_ ]?key|"
    r"private[-_ ]?key|command|workdir|traceback|stack trace|exception|error:|"
    r"bearer\s|mtl_|sk-|ghp_|gho_|ghs_|github_pat_|-----BEGIN|密码|密钥|令牌|口令|出错|报错)|"
    r"""(key|pepper|csrf|otp|body|code|config|argv|env|shell|error|cmd)['"]?\s*[:=]|"""
    r"[{}<>]|[\x60]|[a-zA-Z0-9_=-]{32,}"
)
_PRIVATE = re.compile(PRIVATE, re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class ResearchEntry:
    kind: str
    id: UUID
    code: str
    title: str = field(repr=False)
    status: str
    summary: str = field(default="", repr=False)
    idea_id: UUID | None = None
    rel: str | None = None


def safe_text(text: str) -> str:
    if _PRIVATE.search(text) or redact_text(text) != text:
        return ""
    return " ".join(text.split())


def compact(item: ResearchEntry) -> ResearchEntry:
    return replace(
        item,
        code=safe_text(item.code)[:64],
        title=safe_text(item.title)[:160],
        summary=safe_text(item.summary)[:320],
    )


def validate_lookup(
    ctx: TenantContext, scope: str, operation: str, key: UUID | None, query: str | None
) -> None:
    if not isinstance(scope, str):
        raise ResearchNotFound
    try:
        check_scope(ctx, scope)
    except InvalidResearch:
        raise ResearchNotFound from None
    parts = scope.split("/")
    if not parts[-1].startswith("project:") or parts[1:-1] not in ([], ["domain:research"]):
        raise ResearchNotFound
    if operation == "research.ideas" and key is None and query is None:
        return
    if operation == "research.search" and key is None and isinstance(query, str):
        if query.strip() and "\0" not in query and len(query) <= 200:
            return
    if isinstance(key, UUID):
        if operation in ("research.idea", "research.variant") and query is None:
            return
        if operation == "research.backlinks" and (query is None or query in LINK_KINDS):
            return
    raise ResearchNotFound


class ResearchLookup(Protocol):
    async def lookup(
        self,
        ctx: TenantContext,
        scope: str,
        operation: str,
        *,
        key: UUID | None = None,
        query: str | None = None,
        work: UnitOfWork | None = None,
    ) -> list[ResearchEntry]:
        """Read only an active owned project. Backlink query optionally disambiguates kind."""
        ...
