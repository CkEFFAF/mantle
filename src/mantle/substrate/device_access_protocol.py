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

from mantle.core.permissions import PermissionRule, Policy
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.tasks_protocol import Run

from .protocol import UnitOfWork

type OpClass = Literal["files.read", "files.write", "shell", "agent"]
type ApprovalStatus = Literal["pending", "approved", "denied", "expired", "cancelled"]
type ApprovalClass = OpClass | Literal["permission"]
EXPIRE_APPROVAL = "approval.expire"
APPLY_APPROVAL = "approval.apply"
# A local agent's own permission request during a run (M6-01): decided once, never a grant.
AGENT_PERMISSION = "agent.permission"
# What a request for a permission is about, as a phone asks for one (0011 §1.4). It is kept in the
# review's ``elevate``. A refusal does not end the task: the bot goes on without it.
ADMIN_ACCESS = "device.admin"
SDK_ACCESS = "client.sdk"
OP_CLASSES: dict[str, OpClass] = {
    "files.list": "files.read",
    "files.read": "files.read",
    "files.write": "files.write",
    "shell.exec": "shell",
    "compute.job": "shell",
    "agent.run": "agent",
    AGENT_PERMISSION: "agent",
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


def filesystem(path: str) -> str:
    """The top of the filesystem a normal path is on: ``/``, ``~`` or a drive."""
    return "/" if path.startswith("/") else path.split("/", 1)[0]


def device_root(root: str, path: str, op_class: str) -> str:
    """The boundary to send the device with an authorized path.

    Approving one write grants exactly that path. A device only writes below its boundary, never
    to the boundary itself, so it gets the filesystem instead: the path was matched here, and the
    device still applies its own allowed folders and follows no links.
    """
    return filesystem(path) if op_class == "files.write" and root == path else root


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
    explicit: bool = False
    run_id: UUID | None = None
    at: datetime | None = None


def operation_fingerprint(args: Mapping[str, JsonValue]) -> str:
    encoded = json.dumps(dict(args), sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class Review:
    action: JsonObject
    summary: str
    expires_at: datetime
    tainted_by: tuple[str, ...] = ()
    estimate: JsonObject | None = None

    @property
    def elevate(self) -> str | None:
        found = self.action.get("elevate")
        return found if found in (ADMIN_ACCESS, SDK_ACCESS) else None

    def remember(self, mode: JsonObject) -> JsonObject:
        """Add an explicit, narrow rule without replacing a limit or denial."""
        if (
            self.tainted_by
            or self.action.get("irreversible")
            or self.action.get("multiple_scopes")
            or not self.action.get("scope")
        ):
            raise AccessNotFound
        try:
            parsed = Policy.model_validate(mode)
            addition = PermissionRule.model_validate(
                {
                    "class": self.action["class"],
                    "scope": self.action["scope"],
                    "device": self.action.get("device"),
                    "decision": "allow",
                }
            )
        except (ValueError, KeyError):
            raise AccessNotFound from None
        rules = list(parsed.rules)
        for rule in parsed.rules:
            if rule.action_class != addition.action_class:
                continue
            if rule.device is not None and rule.device != addition.device:
                continue
            if rule.scope and not (str(addition.scope) + "/").startswith(rule.scope + "/"):
                continue
            if rule.limit is not None or rule.decision == "deny":
                raise AccessNotFound
            if (rule.scope, rule.device) == (addition.scope, addition.device):
                rules.remove(rule)
        if len(rules) >= 100:
            raise AccessNotFound
        updated = parsed.model_copy(update={"rules": (*rules, addition)})
        if len(updated.model_dump_json(by_alias=True, exclude_none=True).encode()) > 65536:
            raise AccessNotFound
        return updated.model_dump(mode="json", by_alias=True, exclude_none=True)


@dataclass(frozen=True, slots=True)
class Approval:
    id: UUID
    device_id: UUID | None
    bot_id: UUID
    task_id: UUID | None
    run_id: UUID | None
    op: str
    op_class: ApprovalClass
    path: str
    detail: JsonObject
    status: ApprovalStatus
    remember: bool
    message_id: UUID | None
    created_at: datetime
    decided_at: datetime | None
    review: Review | None = None
    decided_via: str | None = None
    consumed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ApprovalDraft:
    id: UUID
    device_id: UUID | None
    bot_id: UUID
    op: str
    path: str
    task_id: UUID | None = None
    run_id: UUID | None = None
    detail: JsonObject = field(default_factory=dict)
    review: Review | None = None
    invocation: JsonObject | None = field(default=None, repr=False)

    @property
    def op_class(self) -> ApprovalClass:
        return "permission" if self.op == "tool.execute" else OP_CLASSES[self.op]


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
        """Return the boundary for the device. With consume=False, leave the grant intact.

        A bot with full trust needs no folder grant, unless the action itself must be approved.
        """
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

    async def take_invocation(
        self, ctx: TenantContext, run: Run, approval_id: UUID, now: datetime
    ) -> JsonObject | None:
        """Take a native call once. The approval ledger and HTTP responses never include arguments."""
        ...

    async def consume_review(self, ctx: TenantContext, bot_id: UUID, use: ApprovalUse) -> bool:
        """Spend a matching non-device review once, without creating a folder grant."""
        ...

    async def expire(self, ctx: TenantContext, approval_id: UUID, now: datetime) -> Approval | None:
        """Close a due review or return its current state for reconciliation."""
        ...

    async def withdraw(
        self,
        ctx: TenantContext,
        approval_id: UUID,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> Approval | None:
        """Close a request nobody decided: its bot does something else first. ``None`` if it was
        decided or closed before."""
        ...

    async def agent_request(
        self, ctx: TenantContext, run_id: UUID, request: str
    ) -> Approval | None:
        """The approval created for a local agent's permission request in this run."""
        ...

    async def close_agent_requests(
        self, ctx: TenantContext, run_id: UUID, now: datetime, *, request: str | None = None
    ) -> list[Approval]:
        """Cancel the run's undecided agent permission requests when the agent stops."""
        ...

    async def decide(
        self,
        ctx: TenantContext,
        approval_id: UUID,
        approve: bool,
        remember: bool,
        grant_id: UUID,
        now: datetime,
        *,
        via_reply: bool = False,
        reply_message: UUID | None = None,
    ) -> Approval:
        """Decide a pending approval once. Approving grants one use, or a standing grant
        for the folder when ``remember``. An agent permission request grants nothing and
        cannot be remembered. A decided approval raises ``AccessNotFound``."""
        ...
