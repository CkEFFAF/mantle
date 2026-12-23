"""Authorize server-proxied connector operations before their remote dispatch."""

import json
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import timedelta
from hashlib import sha256
from hmac import compare_digest
from typing import Protocol
from uuid import UUID

from pydantic import JsonValue, ValidationError

from mantle.core.permissions import ActionClass, Policy, Verdict
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.trust import RefId
from mantle.substrate.bots_protocol import bot_scope
from mantle.substrate.connectors_protocol import ConnectorTool
from mantle.substrate.device_access_protocol import (
    AccessNotFound,
    Approval,
    ApprovalDraft,
    DeviceAccessStore,
    Review,
    operation_fingerprint,
)
from mantle.substrate.tasks_protocol import Run, Task, owns_run_lease

from .model import ToolDef
from .permissions import ActionRequest, Amount, PermissionEngine, evaluate
from .tools import ToolContext, ToolError, ToolResult

CONNECTOR_PREFIX = "connector_"


@dataclass(frozen=True, slots=True)
class NativeConnector:
    """Bound for one run. Never put a user's external tools in the process registry."""

    definition: ToolDef
    invoke: Callable[[ToolContext, JsonObject, UUID | None], Awaitable[ToolResult]]
    verify: Callable[[], Awaitable[None]]


type ConnectorCatalog = Callable[[ToolContext], Awaitable[tuple[NativeConnector, ...]]]
type AgentConnectorCatalog = Callable[[ToolContext, UUID], Awaitable[tuple[NativeConnector, ...]]]

_OPERATION = "connector.tool"
_CLASSES = frozenset({"read", "record.write", "external.send", "files.write", "spend", "delete"})
_DIGEST = re.compile("[0-9a-f]{64}")
_UUID_REF = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_VERSION = re.compile(r"[0-9]{1,10}")
_SOURCE_KINDS = frozenset(
    {
        "agent",
        "connector",
        "device",
        "email",
        "file",
        "import",
        "memory",
        "message",
        "peer",
        "provider",
        "record",
        "ref",
        "run",
        "skill",
        "task",
        "tool",
        "web",
    }
)
_SOURCE_TAGS = frozenset({"email:source", "web:source"})
_UNIT_LABELS = {"usd": "USD", "gpu_hours": "GPU hours"}
_PRIORITY = {"allow": 0, "ask": 1, "deny": 2}


class ConnectorBinding(Protocol):
    """Structural view of the immutable binding returned by the connector resolver."""

    @property
    def bot_id(self) -> UUID: ...
    @property
    def bot_version(self) -> int: ...
    @property
    def scope_id(self) -> str: ...
    @property
    def workspace_id(self) -> UUID: ...
    @property
    def workspace_version(self) -> int: ...
    @property
    def connector_id(self) -> UUID: ...
    @property
    def connector_version(self) -> int: ...
    @property
    def grant_id(self) -> UUID: ...
    @property
    def tool(self) -> ConnectorTool: ...
    @property
    def action_class(self) -> ActionClass: ...
    @property
    def decision(self) -> Verdict | None: ...


@dataclass(frozen=True, slots=True)
class ConnectorSafety:
    """Live task, lease and budget read by the trusted integration."""

    task: Task
    run: Run
    within_quota: bool
    amount: Amount | None = None
    irreversible: bool = False
    origin_device: UUID | None = None
    target_device: UUID | None = None


@dataclass(frozen=True, slots=True)
class ConnectorApproval:
    approval_id: UUID
    summary: str


@dataclass(frozen=True, slots=True)
class ConnectorPermit:
    # Supply the digest of the exact frozen arguments being dispatched.
    before_dispatch: Callable[[str], Awaitable[None]] = field(repr=False)


@dataclass(frozen=True, slots=True)
class _Assessment:
    verdict: Verdict
    action: ActionRequest
    run: Run


def connector_arguments_digest(arguments: Mapping[str, JsonValue]) -> str:
    """Hash the immutable arguments held by the dispatcher."""
    try:
        encoded = json.dumps(
            dict(arguments), sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("ascii")
    except (TypeError, ValueError, RecursionError):
        raise ToolError("Invalid external tool arguments") from None
    return sha256(encoded).hexdigest()


def _binding_digest(
    call: ToolContext, binding: ConnectorBinding, action: ActionRequest, epoch: int, digest: str
) -> str:
    amount = action.amount
    return operation_fingerprint(
        {
            "operation": _OPERATION,
            "owner": str(call.tenant.user_id),
            "bot": str(binding.bot_id),
            "bot_version": binding.bot_version,
            "task": str(call.task.id),
            "run": str(call.run.id),
            "attempt": call.run.attempt,
            "lease_epoch": epoch,
            "lease_device": str(call.run.device_id) if call.run.device_id else None,
            "scope": binding.scope_id,
            "workspace": str(binding.workspace_id),
            "workspace_version": binding.workspace_version,
            "connector": str(binding.connector_id),
            "connector_version": binding.connector_version,
            "grant": str(binding.grant_id),
            "tool": binding.tool.model_dump(mode="json"),
            "class": binding.action_class,
            "connector_decision": binding.decision,
            "device": str(action.device_id) if action.device_id else None,
            "taint": list(action.tainted_by),
            "irreversible": action.irreversible,
            "amount": {"unit": amount.unit, "value": amount.amount} if amount else None,
            "arguments_digest": digest,
        }
    )


def resumed_approval(run: Run, approval: Approval, epoch: int) -> bool:
    """Recognize the single lease successor of the supervisor's approval wake."""
    # A pinned device claim advances the epoch again after the waiting -> running
    # transition. The original lease device is also covered by the sealed fingerprint.
    device_claim = run.device_id is not None and "acp_connector" in run.checkpoint
    if run.lease_epoch != epoch + 1 + int(device_claim) or run.checkpoint.get("approval_id") != str(
        approval.id
    ):
        return False
    pending = run.checkpoint.get("_wake_pending")
    if isinstance(pending, dict):
        return pending.get("reason") == "approval"
    wake = run.checkpoint.get("wake")
    if not isinstance(wake, dict) or wake.get("lease_epoch") != run.lease_epoch:
        return False
    cause = wake.get("cause")
    return isinstance(cause, str) and (
        cause == "resumed after approval" or cause.startswith("resumed after approval (")
    )


def _review_source(source: RefId) -> RefId:
    """Keep source identities and hash free-form fragments before showing them to an owner."""
    if source in _SOURCE_TAGS:
        return source
    kind, _, reference = source.partition(":")
    if kind not in _SOURCE_KINDS:
        kind = "source"
    identifier, fragment_marker, fragment = reference.partition("#")
    if kind != "source" and _UUID_REF.fullmatch(identifier):
        if not fragment_marker or (kind == "record" and _VERSION.fullmatch(fragment)):
            return f"{kind}:{identifier.lower()}{fragment_marker}{fragment}"
        digest = sha256(fragment.encode("utf-8", "surrogatepass")).hexdigest()[:16]
        return f"{kind}:{identifier.lower()}#{digest}"
    digest = sha256(source.encode("utf-8", "surrogatepass")).hexdigest()[:16]
    return f"{kind}:{digest}"


def _missing_budget_quote(call: ToolContext, action: ActionRequest, clock: Clock) -> bool:
    if action.action_class != "spend":
        return False
    amount = action.amount
    if (
        amount is not None
        and amount.unit == "usd"
        and type(amount.amount) in (int, float)
        and type(amount.used_today) in (int, float)
    ):
        return False
    try:
        mode = Policy.model_validate(call.bot.permission_mode)
    except ValidationError:
        return True  # Invalid policy must fail closed.
    if mode.limits is not None:
        return True
    # Match the applicable rule with the same precedence the engine uses.
    rule = evaluate(call.bot, action, clock.now()).rule
    return rule is not None and mode.rules[rule].limit is not None


class ConnectorPermissions[B: ConnectorBinding]:
    """Front gate for one connector call. The integration owns transport and retry policy."""

    def __init__(
        self,
        engine: PermissionEngine,
        access: DeviceAccessStore,
        clock: Clock,
        ids: IdSource,
        recheck: Callable[[ToolContext, B], Awaitable[ConnectorSafety]],
        *,
        lifetime: timedelta = timedelta(minutes=10),
    ) -> None:
        self._engine = engine
        self._access = access
        self._clock = clock
        self._ids = ids
        self._recheck = recheck
        self._lifetime = lifetime

    async def _assess(self, call: ToolContext, binding: B) -> _Assessment:
        scope = call.task.scope_id or call.bot.scope_id
        if (
            binding.bot_id != call.bot.id
            or binding.bot_version != call.bot.version
            or binding.scope_id != scope
            or call.bot.scope_id != bot_scope(call.tenant.user_id, call.bot.slug)
            or call.run.bot_id != call.bot.id
            or call.task.bot_id != call.bot.id
            or call.run.task_id != call.task.id
            or binding.action_class not in _CLASSES
        ):
            raise ToolError("External tool binding is no longer available")
        try:
            # The integration must also re-resolve the grant, work surface and
            # tool identity. A revoked binding raises here.
            live = await self._recheck(call, binding)
        except Exception:  # noqa: BLE001 - connection and store details stay private.
            raise ToolError("External tool binding is no longer available") from None
        if (
            live.task.id != call.task.id
            or live.task.bot_id != call.bot.id
            or live.task.status != "running"
            or (live.task.scope_id or call.bot.scope_id) != scope
            or live.run.task_id != call.task.id
            or live.run.bot_id != call.bot.id
            or live.run.attempt != call.run.attempt
            or live.run.lease_expires_at is None
            or not owns_run_lease(live.run, call.run, self._clock.now())
        ):
            raise ToolError("External tool run lease is no longer available")
        sources: set[RefId] = (
            set(call.tainted_by) | set(call.run.tainted_by) | set(live.run.tainted_by)
        )
        device = live.origin_device or live.run.device_id
        if device is not None:
            sources.add(f"device:{device}")
        if live.target_device is not None:
            sources.add(f"device:{live.target_device}")
        if call.trust == "untrusted" and not sources:
            sources.add(f"run:{call.run.id}")
        action = ActionRequest(
            binding.bot_id,
            call.run.id,
            binding.action_class,
            scope,
            live.target_device or device,
            amount=live.amount,
            tainted_by=tuple(sorted(sources)),
            irreversible=live.irreversible,
            within_quota=live.within_quota,
        )
        if _missing_budget_quote(call, action, self._clock):
            action = replace(action, within_quota=False)
        policy = await self._engine.decide(call.tenant, action, version=binding.bot_version)
        origin: Verdict = "allow"
        if device is not None and device != action.device_id:
            origin = (
                await self._engine.decide(
                    call.tenant, replace(action, device_id=device), version=binding.bot_version
                )
            ).result
        if not owns_run_lease(live.run, call.run, self._clock.now()):
            raise ToolError("External tool run lease is no longer available")
        decision = max(
            policy.result, origin, binding.decision or "allow", key=_PRIORITY.__getitem__
        )
        if decision == "deny":
            raise ToolError("The external tool call is denied")
        return _Assessment(decision, action, live.run)

    async def authorize(
        self,
        call: ToolContext,
        binding: B,
        arguments_digest: str,
        *,
        approval_id: UUID | None = None,
        pending_arguments: JsonObject | None = None,
    ) -> ConnectorApproval | ConnectorPermit:
        if not _DIGEST.fullmatch(arguments_digest):
            raise ToolError("Invalid external tool arguments")
        assessed = await self._assess(call, binding)
        epoch = assessed.run.lease_epoch
        if approval_id is None and assessed.verdict == "ask":
            fingerprint = _binding_digest(call, binding, assessed.action, epoch, arguments_digest)
            return await self._request(
                call, binding, assessed.action, fingerprint, pending_arguments
            )

        approval = None
        if approval_id is not None:
            approval = await self._access.get(call.tenant, approval_id)
            epoch = self._approved_epoch(call, assessed.run, approval)
        return self._permit(call, binding, assessed, epoch, arguments_digest, approval, approval_id)

    async def restore(
        self, call: ToolContext, binding: B, approval_id: UUID
    ) -> tuple[JsonObject, ConnectorPermit]:
        """Take the sealed arguments once, before discovery. A failed wake burns the grant."""
        assessed = await self._assess(call, binding)
        approval = await self._access.get(call.tenant, approval_id)
        epoch = self._approved_epoch(call, assessed.run, approval)
        saved = await self._access.take_invocation(
            call.tenant, call.run, approval_id, self._clock.now()
        )
        if (
            approval is None
            or saved is None
            or saved.get("operation") != _OPERATION
            or saved.get("fingerprint") != approval.detail.get("fingerprint")
            or not isinstance(arguments := saved.get("connector_arguments"), dict)
        ):
            raise ToolError("The external tool approval is no longer available")
        digest = connector_arguments_digest(arguments)
        return arguments, self._permit(call, binding, assessed, epoch, digest, approval, None)

    def _permit(
        self,
        call: ToolContext,
        binding: B,
        assessed: _Assessment,
        epoch: int,
        arguments_digest: str,
        approval: Approval | None,
        take_at_dispatch: UUID | None,
    ) -> ConnectorPermit:
        fingerprint = _binding_digest(call, binding, assessed.action, epoch, arguments_digest)
        invocation = {"operation": _OPERATION, "fingerprint": fingerprint}
        if approval is not None and approval.detail.get("fingerprint") != fingerprint:
            raise ToolError("The external tool approval no longer matches")

        used = False

        async def before_dispatch(actual_digest: str) -> None:
            nonlocal used
            if used:
                raise ToolError("The external tool permit was already used")
            used = True
            if not _DIGEST.fullmatch(actual_digest) or not compare_digest(
                actual_digest, arguments_digest
            ):
                raise ToolError("The external tool arguments changed")
            if take_at_dispatch is not None:
                saved = await self._access.take_invocation(
                    call.tenant, call.run, take_at_dispatch, self._clock.now()
                )
                if saved != invocation:
                    raise ToolError("The external tool approval is no longer available")
            current = await self._assess(call, binding)
            if approval is not None:
                self._approved_epoch(call, current.run, approval)
            elif current.verdict != "allow":
                raise ToolError("The external tool call now requires approval")
            if _binding_digest(call, binding, current.action, epoch, actual_digest) != fingerprint:
                raise ToolError("The external tool authorization changed")

        return ConnectorPermit(before_dispatch)

    async def _request(
        self,
        call: ToolContext,
        binding: B,
        action: ActionRequest,
        fingerprint: str,
        pending_arguments: JsonObject | None,
    ) -> ConnectorApproval:
        now = self._clock.now()
        connector = str(binding.connector_id)
        tool_fingerprint = operation_fingerprint(
            {"connector_id": connector, "tool": binding.tool.model_dump(mode="json")}
        )
        summary = (
            f"Allow one {binding.action_class} call on connector {connector} "
            f"with operation fingerprint {tool_fingerprint[:16]}?"
        )
        estimate: JsonObject | None = None
        if action.amount is not None and action.amount.unit in _UNIT_LABELS:
            amount = action.amount
            estimate = {"amount": amount.amount, "unit": amount.unit}
            if amount.used_today is not None:
                estimate["used_today"] = amount.used_today
            summary += f" Estimated amount: {amount.amount} {_UNIT_LABELS[amount.unit]}."
        elif action.action_class == "spend":
            summary += " Estimated amount unavailable."
        review = Review(
            {
                "operation": _OPERATION,
                "class": binding.action_class,
                "connector_id": connector,
                "tool_fingerprint": tool_fingerprint,
                "bot_version": binding.bot_version,
                "one_time": True,
                # Deliberately omit scope. Review.remember requires it to add a standing rule.
            },
            summary,
            now + self._lifetime,
            tuple(sorted({_review_source(source) for source in action.tainted_by})),
            estimate,
        )
        invocation: JsonObject = {"operation": _OPERATION, "fingerprint": fingerprint}
        if pending_arguments is not None:
            invocation["connector_arguments"] = pending_arguments
        try:
            approval = await self._access.request(
                call.tenant,
                ApprovalDraft(
                    self._ids(),
                    None,  # A connector review must never create a device folder grant.
                    call.bot.id,
                    "tool.execute",
                    binding.scope_id,
                    call.task.id,
                    call.run.id,
                    {"fingerprint": fingerprint, "lease_epoch": call.run.lease_epoch},
                    review,
                    invocation,
                ),
                now,
            )
        except AccessNotFound:
            raise ToolError("The external tool run lease is no longer available") from None
        return ConnectorApproval(approval.id, summary)

    def _approved_epoch(self, call: ToolContext, run: Run, approval: Approval | None) -> int:
        if (
            approval is None
            or approval.status != "approved"
            or approval.op != "tool.execute"
            or approval.device_id is not None
            or approval.remember
            or approval.decided_via not in ("ui", "reply")
            or approval.consumed_at is not None
            or (approval.bot_id, approval.task_id, approval.run_id)
            != (call.bot.id, call.task.id, call.run.id)
            or approval.path != (call.task.scope_id or call.bot.scope_id)
            or approval.review is None
            or approval.review.action.get("operation") != _OPERATION
            or approval.review.action.get("one_time") is not True
            or approval.review.expires_at <= self._clock.now()
        ):
            raise ToolError("The external tool approval is no longer available")
        epoch = approval.detail.get("lease_epoch")
        if type(epoch) is not int or not resumed_approval(run, approval, epoch):
            raise ToolError("The external tool approval does not match the resumed run")
        return epoch
