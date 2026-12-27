"""Research workbench core: ideas, variants, repos, links, counters (m32 §2.1, R-01).

Everything lives in a project scope of the owner (``user:<id>/…/project:<name>``). Links connect
any two research objects of the same owner and give backlinks. Rows of other accounts raise
``ResearchNotFound``.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.grants import grant_scope
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

type IdeaStatus = Literal["idea", "active", "concluded", "abandoned"]
type VariantStatus = Literal["idea", "ready", "queued", "running", "done", "abandoned"]
type LinkOrigin = Literal["field", "mention", "manual"]
type CounterKind = Literal["F", "C", "B", "T", "G", "D", "M"]

KINDS = (
    "idea",
    "variant",
    "run",
    "finding",
    "claim",
    "baseline",
    "snapshot",
    "board",
    "report",
    "doc",
    "paper",
    "code",
    "queue_item",
    "message",
    "asset",
)
RELS = (
    "source",
    "evidence",
    "derived_from",
    "uses_code",
    "baseline_of",
    "resolves",
    "embeds",
    "mentions",
)
IDEA_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")
VARIANT_SLUG = re.compile(r"[a-z0-9][a-z0-9.-]{0,47}")


class ResearchNotFound(LookupError):
    """The row does not exist or belongs to someone else."""


class ResearchConflict(ValueError):
    def __init__(self, current: int) -> None:
        super().__init__("The item changed since it was read, or the slug is taken")
        self.current = current


class ResearchInUse(ValueError):
    """Something still depends on it: ``running``, ``queued`` or ``test_eval``."""


class InvalidResearch(ValueError):
    """A value is out of range; the message names the field."""


@dataclass(frozen=True, slots=True)
class Idea:
    id: UUID
    scope_id: str
    slug: str
    title: str
    origin: str = ""
    status: IdeaStatus = "idea"
    tags: tuple[str, ...] = ()
    conclusion: str = ""
    created_by: JsonObject = field(default_factory=dict)
    version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None


SIDE_TAG = "运维"
"""An idea with this tag holds side jobs (reading logs, offline analysis), not experiments."""

BRIEF = {
    "origin": 600,
    "conclusion": 1000,
    "change_summary": 400,
    "result_summary": 800,
    "analysis": 1500,
}
"""How long a bot or a token may write these. What a finding, document or paper already says is
cited with ``[[F-01]]`` and not copied (0023 §2). The owner's own texts have the wider limits."""


@dataclass(frozen=True, slots=True)
class Variant:
    id: UUID
    idea_id: UUID
    slug: str
    title: str
    parent_id: UUID | None = None
    change_summary: str = ""
    config: JsonObject = field(default_factory=dict)
    code_refs: tuple[JsonObject, ...] = ()
    status: VariantStatus = "idea"
    result_summary: str = ""
    key_metric: JsonObject | None = None
    created_by: JsonObject = field(default_factory=dict)
    version: int = 1
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Repo:
    id: UUID
    scope_id: str
    name: str
    device_id: UUID | None
    path: str
    remote_url: str | None = None
    version: int = 1


@dataclass(frozen=True, slots=True)
class Link:
    id: UUID
    src_kind: str
    src_id: UUID
    dst_kind: str
    rel: str
    dst_id: UUID | None = None
    dst_key: str | None = None
    origin: LinkOrigin = "manual"
    created_by: JsonObject = field(default_factory=dict)
    created_at: datetime | None = None


def check_scope(ctx: TenantContext, scope_id: str) -> None:
    try:
        canonical = grant_scope(scope_id)
    except ValueError:
        raise InvalidResearch("scope_id") from None
    if (
        not scope_id.startswith(f"user:{ctx.user_id}/")
        or "/project:" not in scope_id
        or scope_id != canonical
    ):
        raise InvalidResearch("scope_id")


def check_idea(idea: Idea) -> None:
    if IDEA_SLUG.fullmatch(idea.slug) is None:
        raise InvalidResearch("slug")
    if (
        not idea.title.strip()
        or len(idea.title) > 120
        or len(idea.origin) > 8000
        or len(idea.conclusion) > 8000
    ):
        raise InvalidResearch("title")
    if len(idea.tags) > 16 or any(not t.strip() or len(t) > 40 for t in idea.tags):
        raise InvalidResearch("tags")


def check_variant(variant: Variant) -> None:
    if VARIANT_SLUG.fullmatch(variant.slug) is None:
        raise InvalidResearch("slug")
    if (
        not variant.title.strip()
        or len(variant.title) > 120
        or len(variant.change_summary) > 2000
        or len(variant.result_summary) > 4000
    ):
        raise InvalidResearch("title")
    if len(variant.code_refs) > 32:
        raise InvalidResearch("code_refs")
    for ref in variant.code_refs:
        commit = ref.get("commit")
        if (
            not isinstance(commit, str)
            or re.fullmatch(r"[0-9a-f]{40}", commit) is None
            or not isinstance(ref.get("path"), str)
        ):
            raise InvalidResearch("code_refs")


def check_link(link: Link) -> None:
    if link.src_kind not in KINDS or link.dst_kind not in KINDS or link.rel not in RELS:
        raise InvalidResearch("kind")
    if (link.dst_id is None) == (link.dst_key is None):
        raise InvalidResearch("dst")
    if link.dst_key is not None and len(link.dst_key) > 400:
        raise InvalidResearch("dst_key")


class ResearchStore(Protocol):
    async def ideas(self, ctx: TenantContext, scope_id: str | None = None) -> list[Idea]: ...

    async def get_idea(self, ctx: TenantContext, idea_id: UUID) -> Idea: ...

    async def save_idea(
        self, ctx: TenantContext, idea: Idea, now: datetime, *, expected: int | None = None
    ) -> Idea: ...

    async def delete_idea(self, ctx: TenantContext, idea_id: UUID, expected: int) -> None:
        """With its variants, its notes and every link to them. Runs stay, without a variant.
        ``ResearchInUse`` while one of them is queued or runs, or has a test evaluation."""
        ...

    async def variants(self, ctx: TenantContext, idea_id: UUID) -> list[Variant]: ...

    async def get_variant(self, ctx: TenantContext, variant_id: UUID) -> Variant: ...

    async def save_variant(
        self, ctx: TenantContext, variant: Variant, now: datetime, *, expected: int | None = None
    ) -> Variant: ...

    async def delete_variant(self, ctx: TenantContext, variant_id: UUID, expected: int) -> None:
        """As ``delete_idea``, for one variant. Those derived from it lose their parent."""
        ...

    async def repos(self, ctx: TenantContext, scope_id: str | None = None) -> list[Repo]: ...

    async def save_repo(
        self, ctx: TenantContext, repo: Repo, now: datetime, *, expected: int | None = None
    ) -> Repo: ...

    async def links(
        self,
        ctx: TenantContext,
        *,
        src_id: UUID | None = None,
        dst_id: UUID | None = None,
        dst_key: str | None = None,
    ) -> list[Link]: ...

    async def add_link(self, ctx: TenantContext, link: Link, now: datetime) -> Link:
        """Idempotent: the same link returns the stored one."""
        ...

    async def delete_link(self, ctx: TenantContext, link_id: UUID) -> None: ...

    async def next_code(self, ctx: TenantContext, scope_id: str, kind: CounterKind) -> int:
        """Allocate the next number of a kind in a project (F-01, C-01, …)."""
        ...
