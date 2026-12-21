"""Codebase cards (m32 §4.17): what a newcomer (person or bot) needs to start discussing a repo —
datasets, model architecture, entry points, configs, dependencies — scanned on the device, plus a
written summary. Excerpts are short sources of the key classes the owner chose to share."""

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

CARD_KEYS = frozenset(
    {
        "commit",
        "branch",
        "language",
        "frameworks",
        "entry",
        "datasets",
        "models",
        "losses",
        "configs",
        "files",
        "deps",
        "license",
        "tree",
        "warnings",
    }
)


class CodeCardNotFound(LookupError):
    pass


class CodeCardConflict(ValueError):
    def __init__(self, current: int) -> None:
        super().__init__("version_conflict")
        self.current = current


class InvalidCodeCard(ValueError):
    """The message names the field."""


@dataclass(frozen=True, slots=True)
class CodeCard:
    repo_id: UUID
    commit: str = ""
    card: JsonObject = field(default_factory=dict)
    excerpts: JsonObject = field(default_factory=dict)
    summary: str = ""
    summary_by: JsonObject = field(default_factory=dict)
    scanned_at: datetime | None = None
    version: int = 1
    updated_at: datetime | None = None


def check_card(card: CodeCard) -> None:
    if set(card.card) - CARD_KEYS:
        raise InvalidCodeCard("card")
    if len(json.dumps(card.card)) > 262144:
        raise InvalidCodeCard("card")
    excerpts: Any = card.excerpts
    if len(json.dumps(excerpts)) > 524288 or len(excerpts) > 200:
        raise InvalidCodeCard("excerpts")
    for value in excerpts.values():
        if (
            not isinstance(value, dict)
            or not isinstance(value.get("path"), str)
            or not isinstance(value.get("code"), str)
            or len(value["code"]) > 20000
        ):
            raise InvalidCodeCard("excerpts")
    if len(card.commit) > 64 or len(card.summary) > 8000:
        raise InvalidCodeCard("summary")


class CodeCardStore(Protocol):
    async def project(self, ctx: TenantContext, repo_id: UUID) -> str: ...

    async def get(self, ctx: TenantContext, repo_id: UUID) -> CodeCard: ...

    async def save(
        self, ctx: TenantContext, card: CodeCard, now: datetime, *, expected: int | None = None
    ) -> CodeCard:
        """Insert or replace the card of one of the owner's repos (``expected`` guards updates)."""
        ...
