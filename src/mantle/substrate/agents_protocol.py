"""Device inventory and agent usage, kept separate from provider billing."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

type Tier = Literal["acp", "cli", "terminal"]
type AgentStatus = Literal["running", "done", "failed", "cancelled"]


class AgentMissing(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Adapter:
    id: UUID
    adapter: str
    tier: Tier
    version: str | None
    auth_status: Literal["ok", "needs_login", "unknown"]
    available: bool
    detected_at: datetime


@dataclass(frozen=True, slots=True)
class AgentSession:
    id: UUID
    install_id: UUID
    run_id: UUID
    lease_epoch: int
    workspace: JsonObject
    started_at: datetime
    status: AgentStatus = "running"
    external_session_id: str | None = None
    usage: JsonObject | None = None
    finished_at: datetime | None = None


class AgentStore(Protocol):
    async def refresh(
        self, ctx: TenantContext, device: UUID, items: list[Adapter], at: datetime
    ) -> None:
        raise NotImplementedError

    async def installs(self, ctx: TenantContext, device: UUID) -> list[Adapter]:
        raise NotImplementedError

    async def start(self, ctx: TenantContext, session: AgentSession) -> None:
        raise NotImplementedError

    async def finish(self, ctx: TenantContext, session: AgentSession) -> None:
        raise NotImplementedError

    async def sessions(self, ctx: TenantContext, device: UUID) -> list[AgentSession]:
        raise NotImplementedError
