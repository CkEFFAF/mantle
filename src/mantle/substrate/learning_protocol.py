"""Learning knowledge web: spaces, knowledge points, memberships, links, settings (m31 §2.1, L-01).

A knowledge point (node) belongs to the user, not to a space; spaces hold it as trunk or detail.
Links join two points with a typed relation. AI-suggested links wait (``suggested``) unless their
confidence and type meet the user's auto-accept settings, in which case they are accepted but
``verified`` stays false until the user confirms them. Rows of other accounts raise
``LearningNotFound``.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from urllib.parse import urlsplit
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork

type SpaceKind = Literal["interview", "research", "work", "hobby"]
type KnownState = Literal["none", "inferred", "confirmed", "unsure"]
type Role = Literal["trunk", "detail", "anchor"]
type MemberState = Literal["todo", "joined"]
type LinkType = Literal["pre", "cause", "part", "ana", "con", "ex", "undecided"]
type Origin = Literal["ai", "material", "user"]
type LinkStatus = Literal["suggested", "accepted", "ignored"]
type SourceKind = Literal["paste", "conversation", "library", "research", "paper", "web"]
type SourceStatus = Literal["ready", "extracting", "removed"]

SOURCE_TEXT_LIMIT = 200_000

SPACE_KINDS: tuple[SpaceKind, ...] = ("interview", "research", "work", "hobby")
KNOWN_STATES: tuple[KnownState, ...] = ("none", "inferred", "confirmed", "unsure")
LINK_TYPES: tuple[LinkType, ...] = ("pre", "cause", "part", "ana", "con", "ex", "undecided")
THINKING_TYPES: frozenset[str] = frozenset({"cause", "ana", "con"})
"""Types that need the learner's own thinking; they are never auto-accepted by default."""


class LearningNotFound(LookupError):
    """The row does not exist or belongs to someone else."""


class LearningConflict(ValueError):
    def __init__(self, current: int) -> None:
        super().__init__("The item changed since it was read")
        self.current = current


class SpaceInUse(ValueError):
    """The space still holds something that must be dealt with first."""


class InvalidLearning(ValueError):
    """A value is out of range; the message names the field."""


@dataclass(frozen=True, slots=True)
class Space:
    id: UUID
    title: str
    kind: SpaceKind = "hobby"
    trunk_order: tuple[UUID, ...] = ()
    version: int = 1
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Node:
    id: UUID
    label: str
    sense: str = ""
    """One line telling this point apart from others with the same label."""
    gist: str = ""
    aliases: tuple[str, ...] = ()
    known_state: KnownState = "none"
    version: int = 1
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Membership:
    space_id: UUID
    node_id: UUID
    role: Role = "detail"
    state: MemberState = "todo"
    joined_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Evidence:
    quote: str
    source_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class Link:
    id: UUID
    src: UUID
    dst: UUID
    type: LinkType
    note: str = ""
    reason: str = ""
    confidence: float = 1.0
    origin: Origin = "user"
    status: LinkStatus = "accepted"
    verified: bool = True
    evidence: tuple[Evidence, ...] = ()
    created_by: JsonObject = field(default_factory=dict)
    version: int = 1
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class KnownRelation:
    """Minimal directional evidence for learning.known, without notes or source text."""

    id: UUID
    src: str
    dst: str
    type: LinkType
    matched: str


@dataclass(frozen=True, slots=True)
class Settings:
    auto_threshold: float = 0.85
    auto_types: tuple[LinkType, ...] = ("part", "ex", "pre")
    ask_batch: int = 5
    auto_calibrate: bool = True
    version: int = 0
    """0 until the user saves settings for the first time."""


@dataclass(frozen=True, slots=True)
class Source:
    """A material the learner added. Its text is untrusted: used for extraction and quotes only."""

    id: UUID
    title: str
    kind: SourceKind
    text: str
    sha256: str
    space_id: UUID | None = None
    status: SourceStatus = "ready"
    added_nodes: tuple[UUID, ...] = ()
    added_links: tuple[UUID, ...] = ()
    created_at: datetime | None = None
    url: str = ""
    """Where a ``web`` source was read. Its text is what the agent copied, not a checked copy."""


def web_url(value: str) -> str:
    """A plain public address: http(s), a host, no account in it."""
    try:
        parts = urlsplit(value)
        known = parts.scheme in ("http", "https") and parts.hostname and parts.username is None
    except ValueError:
        known = False
    if not known or len(value) > 2000 or any(c.isspace() or not c.isprintable() for c in value):
        raise InvalidLearning("url")
    return value


def _text(name: str, value: str, limit: int, *, required: bool = False) -> None:
    clean = value.strip()
    if (required and not clean) or len(clean) > limit:
        raise InvalidLearning(name)


def check_space(space: Space) -> None:
    _text("title", space.title, 80, required=True)
    if space.kind not in SPACE_KINDS or len(space.trunk_order) > 12:
        raise InvalidLearning("kind")


def check_node(node: Node) -> None:
    _text("label", node.label, 60, required=True)
    _text("sense", node.sense, 80)
    _text("gist", node.gist, 400)
    if len(node.aliases) > 8 or any(not a.strip() or len(a) > 60 for a in node.aliases):
        raise InvalidLearning("aliases")
    if node.known_state not in KNOWN_STATES:
        raise InvalidLearning("known_state")


def check_link(link: Link) -> None:
    if link.src == link.dst:
        raise InvalidLearning("dst")
    if link.type not in LINK_TYPES:
        raise InvalidLearning("type")
    if link.type == "undecided" and link.status != "suggested":
        raise InvalidLearning("type")
    _text("note", link.note, 200)
    _text("reason", link.reason, 200)
    if not 0.0 <= link.confidence <= 1.0:
        raise InvalidLearning("confidence")
    if len(link.evidence) > 3 or any(len(e.quote) > 120 for e in link.evidence):
        raise InvalidLearning("evidence")


def check_settings(settings: Settings) -> None:
    if not 0.70 <= settings.auto_threshold <= 0.95:
        raise InvalidLearning("auto_threshold")
    if not 3 <= settings.ask_batch <= 10:
        raise InvalidLearning("ask_batch")
    if any(t not in LINK_TYPES or t == "undecided" for t in settings.auto_types):
        raise InvalidLearning("auto_types")


def check_source(source: Source) -> None:
    _text("title", source.title, 200, required=True)
    if not source.text.strip() or len(source.text) > SOURCE_TEXT_LIMIT:
        raise InvalidLearning("text")
    if len(source.sha256) != 64:
        raise InvalidLearning("sha256")
    if source.kind == "web":
        web_url(source.url)
    elif source.url:
        raise InvalidLearning("url")


class LearningStore(Protocol):
    async def spaces(self, ctx: TenantContext) -> list[Space]: ...

    async def save_space(
        self,
        ctx: TenantContext,
        space: Space,
        now: datetime,
        *,
        expected: int | None = None,
        work: UnitOfWork | None = None,
    ) -> Space: ...

    async def delete_space(
        self, ctx: TenantContext, space_id: UUID, *, only_empty: bool = False
    ) -> None:
        """Remove the space with its memberships, deleted books, notes and visuals.

        Points, links and materials stay. A book that is not deleted yet refuses with
        ``SpaceInUse``; with ``only_empty`` any edit or content in the space does.
        """
        ...

    async def nodes(
        self, ctx: TenantContext, *, ids: tuple[UUID, ...] | None = None, text: str | None = None
    ) -> list[Node]:
        """All points (or these ids, or matching ``text`` in label / alias / sense)."""
        ...

    async def save_node(
        self, ctx: TenantContext, node: Node, now: datetime, *, expected: int | None = None
    ) -> Node:
        """A duplicate label + sense raises ``LearningConflict``."""
        ...

    async def delete_node(self, ctx: TenantContext, node_id: UUID) -> None: ...

    async def memberships(
        self, ctx: TenantContext, space_id: UUID | None = None
    ) -> list[Membership]: ...

    async def set_membership(
        self, ctx: TenantContext, membership: Membership, now: datetime
    ) -> Membership: ...

    async def remove_membership(
        self, ctx: TenantContext, space_id: UUID, node_id: UUID
    ) -> None: ...

    async def links(
        self,
        ctx: TenantContext,
        *,
        statuses: tuple[LinkStatus, ...] = ("accepted",),
        node_ids: tuple[UUID, ...] | None = None,
    ) -> list[Link]: ...

    async def known_relations(
        self,
        ctx: TenantContext,
        text: str,
        *,
        bot_id: UUID | None = None,
        run_id: UUID | None = None,
        space_id: UUID | None = None,
    ) -> list[KnownRelation]:
        """Up to 50 verified links from joined points to confirmed neighbours in the same space.

        Match only unambiguous labels or aliases across the owner's web. Keep the longest
        matching name per endpoint, so a link can occur twice if both endpoints match.
        """
        ...

    async def get_link(self, ctx: TenantContext, link_id: UUID) -> Link: ...

    async def save_link(
        self, ctx: TenantContext, link: Link, now: datetime, *, expected: int | None = None
    ) -> Link:
        """A live link with the same ends and type raises ``LearningConflict``."""
        ...

    async def delete_link(self, ctx: TenantContext, link_id: UUID) -> None: ...

    async def settings(self, ctx: TenantContext) -> Settings: ...

    async def save_settings(
        self, ctx: TenantContext, settings: Settings, now: datetime, *, expected: int
    ) -> Settings: ...

    async def sources(self, ctx: TenantContext, space_id: UUID | None = None) -> list[Source]:
        """Live sources (not removed), newest first, without their text."""
        ...

    async def get_source(self, ctx: TenantContext, source_id: UUID) -> Source:
        """One source with its text."""
        ...

    async def add_source(self, ctx: TenantContext, source: Source, now: datetime) -> Source:
        """A live source with the same ``sha256`` raises ``LearningConflict``."""
        ...

    async def record_additions(
        self,
        ctx: TenantContext,
        source_id: UUID,
        nodes: tuple[UUID, ...],
        links: tuple[UUID, ...],
        now: datetime,
    ) -> Source:
        """Remember what extraction from this source added, so removing it can withdraw them."""
        ...

    async def mark_source(
        self, ctx: TenantContext, source_id: UUID, status: SourceStatus, now: datetime
    ) -> Source: ...
