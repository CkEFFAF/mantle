"""Personal named workspaces. Panel references are data, never URLs or code."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork


class InvalidLayout(ValueError):
    """Malformed tree, panel reference or name."""


class LayoutUnavailable(LookupError):
    """Layout, scope or referenced resource is unavailable to the owner."""


class LayoutConflict(ValueError):
    """Stale revision or attempted context change."""


class LayoutExists(ValueError):
    """Duplicate name within this context."""


@dataclass(frozen=True, slots=True)
class LayoutDraft:
    scope_id: str | None
    name: str
    tree: JsonObject
    is_default: bool


@dataclass(frozen=True, slots=True)
class Layout(LayoutDraft):
    id: UUID
    version: int
    updated_at: datetime


@dataclass(slots=True)
class PanelTargets:
    chats: list[UUID] = field(default_factory=list)
    devices: list[UUID] = field(default_factory=list)
    records: set[UUID] = field(default_factory=set)
    documents: set[UUID] = field(default_factory=set)

    def add(self, tab: str) -> None:
        if tab in (
            "overview",
            "tasks",
            "experiments",
            "usage",
            "devices",
            "memory",
            "files",
            "library",
            "documents",
            "records",
        ):
            return
        kind, _, raw = tab.partition(":")
        if kind not in ("chat", "files", "documents", "records") or len(raw) != 36:
            raise InvalidLayout
        try:
            target = UUID(raw)
        except ValueError:
            raise InvalidLayout from None
        if str(target) != raw:
            raise InvalidLayout
        if kind == "chat":
            self.chats.append(target)
        elif kind == "files":
            self.devices.append(target)
        else:
            self.records.add(target)
            if kind == "documents":
                self.documents.add(target)


def validate_layout(draft: LayoutDraft) -> PanelTargets:
    """Bound the whole tree, including inactive tabs, before accessing any panels."""
    if (
        not 1 <= len(draft.name) <= 60
        or draft.name != draft.name.strip()
        or not draft.name.isprintable()
    ):
        raise InvalidLayout
    seen: set[str] = set()
    targets = PanelTargets()
    groups = 0

    def visit(node: JsonValue, depth: int) -> None:
        nonlocal groups
        if not isinstance(node, dict) or depth > 5:
            raise InvalidLayout
        if node.get("type") == "split":
            sizes = node.get("sizes")
            children = node.get("children")
            if (
                node.keys() != {"type", "dir", "sizes", "children"}
                or node["dir"] not in ("row", "column")
                or not isinstance(sizes, list)
                or len(sizes) != 2
                or not isinstance(sizes[0], int)
                or not isinstance(sizes[1], int)
                or not 10 <= sizes[0] <= 90
                or sizes[0] + sizes[1] != 100
                or not isinstance(children, list)
                or len(children) != 2
            ):
                raise InvalidLayout
            for child in children:
                visit(child, depth + 1)
            return
        groups += 1
        tabs = node.get("tabs")
        if (
            node.keys() != {"type", "tabs", "active"}
            or node["type"] != "group"
            or groups > 6
            or not isinstance(tabs, list)
            or not 1 <= len(tabs) <= 24
            or node["active"] not in tabs
        ):
            raise InvalidLayout
        for tab in tabs:
            if not isinstance(tab, str) or len(tab) > 46 or tab in seen or len(seen) >= 24:
                raise InvalidLayout
            seen.add(tab)
            targets.add(tab)

    visit(draft.tree, 0)
    return targets


class LayoutStore(Protocol):
    async def list_layouts(
        self,
        ctx: TenantContext,
        scope_id: str | None,
        *,
        after: UUID | None = None,
        limit: int = 50,
    ) -> list[Layout]:
        """List this owner's layouts in a single context, ordered by increasing ID."""

    async def get(self, ctx: TenantContext, layout_id: UUID) -> Layout:
        """Return a private snapshot or raise LayoutUnavailable."""

    async def save(
        self,
        ctx: TenantContext,
        layout_id: UUID,
        draft: LayoutDraft,
        now: datetime,
        *,
        expected: int | None = None,
        work: UnitOfWork | None = None,
    ) -> Layout:
        """Create or replace an expected revision, atomically switching the default."""

    async def delete(
        self, ctx: TenantContext, layout_id: UUID, expected: int, *, work: UnitOfWork | None = None
    ) -> None:
        """Remove only the expected revision of the owner's layout."""
