"""Folder grants for bot work on devices, and the approvals that ask for them (focus F-01).

A bot may run an operation on one of its owner's devices when a grant covers the device,
the operation class and the folder (the command's working folder or the file's path). A
grant can be for every bot or one bot, and either standing or good for a number of uses.
Without a grant the bot asks: an approval waits for the owner's decision.
"""

import hashlib
import json
import posixpath
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

type OpClass = Literal["files.read", "files.write", "shell", "agent"]
type ApprovalStatus = Literal["pending", "approved", "denied"]
OP_CLASSES: dict[str, OpClass] = {
    "files.list": "files.read",
    "files.read": "files.read",
    "files.write": "files.write",
    "shell.exec": "shell",
    "agent.run": "agent",
}


class AccessNotFound(LookupError):
    pass


class InvalidPath(ValueError):
    pass


def normal_path(raw: str) -> str:
    """A canonical absolute path for matching; ``..`` segments are refused."""
    text = raw.replace("\\", "/").strip()
    if not text or "\x00" in text or len(text) > 1024:
        raise InvalidPath("A path is required")
    if ".." in text.split("/"):
        raise InvalidPath("Paths may not contain ..")
    windows = len(text) >= 2 and text[1] == ":"
    if not text.startswith("/") and not text.startswith("~") and not windows:
        raise InvalidPath("Use an absolute path")
    normal = posixpath.normpath(text)
    return normal.lower() if windows else normal


def covers(root: str, path: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/") or root == "/"


@dataclass(frozen=True, slots=True)
class FolderGrant:
    id: UUID
    device_id: UUID
    root: str
    op_class: OpClass
    bot_id: UUID | None
    uses_left: int | None
    created_at: datetime
    approval_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class ApprovalUse:
    task_id: UUID
    op: str
    fingerprint: str


def operation_fingerprint(args: Mapping[str, JsonValue]) -> str:
    encoded = json.dumps(dict(args), sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class Approval:
    id: UUID
    device_id: UUID
    bot_id: UUID
    task_id: UUID | None
    run_id: UUID | None
    op: str
    op_class: OpClass
    path: str
    detail: JsonObject
    status: ApprovalStatus
    remember: bool
    message_id: UUID | None
    created_at: datetime
    decided_at: datetime | None


@dataclass(frozen=True, slots=True)
class ApprovalDraft:
    id: UUID
    device_id: UUID
    bot_id: UUID
    op: str
    path: str
    task_id: UUID | None = None
    run_id: UUID | None = None
    detail: JsonObject = field(default_factory=dict)

    @property
    def op_class(self) -> OpClass:
        return OP_CLASSES[self.op]


class DeviceAccessStore(Protocol):
    async def grants(self, ctx: TenantContext, device_id: UUID) -> list[FolderGrant]: ...

    async def grant(self, ctx: TenantContext, grant: FolderGrant) -> FolderGrant:
        """An unknown device or bot raises ``AccessNotFound``."""
        ...

    async def revoke(self, ctx: TenantContext, grant_id: UUID) -> None: ...

    async def use(
        self,
        ctx: TenantContext,
        device_id: UUID,
        op_class: OpClass,
        path: str,
        bot_id: UUID,
        approval: ApprovalUse | None = None,
        *,
        consume: bool = True,
    ) -> str | None:
        """Return the authorized root. With consume=False, leave the grant intact."""
        raise NotImplementedError

    async def request(
        self, ctx: TenantContext, draft: ApprovalDraft, now: datetime
    ) -> Approval: ...

    async def attach_message(
        self, ctx: TenantContext, approval_id: UUID, message_id: UUID
    ) -> None: ...

    async def approvals(
        self, ctx: TenantContext, *, status: ApprovalStatus | None = "pending", limit: int = 50
    ) -> list[Approval]:
        """Newest first."""
        ...

    async def get(self, ctx: TenantContext, approval_id: UUID) -> Approval | None: ...

    async def decide(
        self,
        ctx: TenantContext,
        approval_id: UUID,
        approve: bool,
        remember: bool,
        grant_id: UUID,
        now: datetime,
    ) -> Approval:
        """Decide a pending approval once. Approving grants one use, or a standing grant
        for the folder when ``remember``. A decided approval raises ``AccessNotFound``."""
        ...
