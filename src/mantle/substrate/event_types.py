"""The m26 audit event registry and its constrained JSON payloads."""

from collections.abc import Mapping
from ipaddress import ip_network
from types import MappingProxyType
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    ValidationError,
)

from mantle.core.grants import GrantOperation, grant_scope
from mantle.core.permissions import ActionClass
from mantle.core.redaction import is_sensitive_field


class EventValidationError(ValueError):
    """A safe explanation of why an event cannot be stored."""


def _network_prefix(value: str) -> str:
    network = ip_network(value, strict=True)
    if (network.version, network.prefixlen) not in {(4, 24), (6, 48)}:
        raise ValueError("Expected an IPv4 /24 or IPv6 /48 network")
    return str(network)


def _shared_scope(value: str) -> str:
    if not value.startswith("group:") or grant_scope(value) != value:
        raise ValueError("Expected a shared scope")
    return value


type _NetworkPrefix = Annotated[
    str,
    StringConstraints(max_length=42, pattern=r"^[0-9a-fA-F:.]+/(24|48)$"),
    AfterValidator(_network_prefix),
]
type _Sha256Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
type _Result = Literal["succeeded", "failed", "denied", "allowed", "pending"]
type _DenialReason = Literal[
    "unauthenticated",
    "forbidden",
    "scope_forbidden",
    "not_found",
    "step_up_required",
    "mfa_required",
    "approval_required",
    "rate_limited",
    "locked",
    "usage_limit_reached",
]


class _UserPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    user_id: UUID | None = None
    result: _Result | None = None


class _AccessPayload(_UserPayload):
    client_ip_prefix: _NetworkPrefix | None = None
    user_agent_digest: _Sha256Digest | None = None


class _LoginPayload(_AccessPayload):
    new_browser: bool | None = None


class _DeniedPayload(_AccessPayload):
    operation: GrantOperation
    reason: _DenialReason


class _SessionPayload(_UserPayload):
    session_id: UUID | None = None


class _CredentialPayload(_UserPayload):
    credential_id: UUID | None = None


class _TokenPayload(_UserPayload):
    token_id: UUID | None = None


class _DevicePayload(_UserPayload):
    device_id: UUID | None = None


class _EnrollmentPayload(_DevicePayload):
    token_id: UUID | None = None


class _InvitationPayload(_DevicePayload):
    invitation_id: UUID | None = None


class _InstanceSettingsPayload(_UserPayload):
    settings_version: int = Field(ge=1)


class _RegistrationInvitePayload(_UserPayload):
    invitation_id: UUID


class _LearningDuePayload(_UserPayload):
    count: int = Field(ge=1)


class _ExamDuePayload(_UserPayload):
    plan_id: UUID
    count: int = Field(ge=1, le=30)


class _MemoryRequestPayload(_UserPayload):
    bot_id: UUID
    run_id: UUID
    approval_id: UUID
    count: int = Field(ge=1, le=32)


class _MemoryDecisionPayload(_UserPayload):
    bot_id: UUID
    memory_id: UUID
    decision: Literal["once", "always", "deny", "revoke"]


class _GrantPayload(_DevicePayload):
    grant_id: UUID | None = None
    grantee_id: UUID | None = None


class _GuestJobPayload(_DevicePayload):
    grant_id: UUID
    grantee_id: UUID
    job_id: UUID
    stage: Literal["started", "finished", "failed", "cancelled"]


class _RemotePayload(_DevicePayload):
    remote_id: UUID
    kind: Literal["terminal", "browser", "desktop"]
    reason: (
        Literal["closed", "idle", "expired", "left", "device_offline", "device_ended"] | None
    ) = None


class _GroupPayload(_UserPayload):
    group_id: UUID
    member_id: UUID | None = None
    role: Literal["owner", "editor", "viewer"] | None = None


class _SpaceProposalPayload(_UserPayload):
    group_id: UUID
    proposal_id: UUID


class _SharedMemoryPayload(_SpaceProposalPayload):
    memory_id: UUID


class _ScopePayload(_UserPayload):
    kind: str = Field(max_length=32, pattern=r"^[a-z]+$")


class _PermissionPayload(_DevicePayload):
    category: ActionClass | Literal["shell.exec"]
    rule: Literal[
        "owner",
        "share",
        "preset",
        "rule",
        "quota",
        "quiet",
        "tainted",
        "irreversible",
        "full_trust",
        "inactive",
        "invalid_mode",
        "locked_action",
        "user_only",
        "device_limit",
        "unknown_cost",
        "changed",
        "admin_off",
        "admin_unset",
    ]
    bot_id: UUID | None = None
    rule_index: int | None = Field(default=None, ge=0, lt=100)
    tainted: bool
    result: Literal["allowed", "denied", "pending"]


class _ApprovalPayload(_UserPayload):
    approval_id: UUID
    bot_id: UUID
    status: Literal["pending", "approved", "denied", "expired", "cancelled"]


class _CommentPayload(_UserPayload):
    comment_id: UUID
    version: int = Field(ge=1)


class _SnapshotPayload(_UserPayload):
    document_id: UUID
    version_id: UUID
    seq: int = Field(ge=0)


class _LibraryPayload(_UserPayload):
    item_id: UUID
    restored: bool | None = None
    version: int = Field(ge=1)


class _RecordPayload(_UserPayload):
    record_id: UUID
    type: str = Field(max_length=64, pattern=r"^[a-z][a-z0-9_.]*$")
    rel: str | None = Field(default=None, max_length=32, pattern=r"^[a-z][a-z0-9_]*$")
    target_id: UUID | None = None


class _MaintainedPayload(_UserPayload):
    day: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    expire: int = Field(default=0, ge=0)
    archive: int = Field(default=0, ge=0)
    promote: int = Field(default=0, ge=0)
    demote: int = Field(default=0, ge=0)
    supersede: int = Field(default=0, ge=0)
    purge: int = Field(default=0, ge=0)
    archive_episodes: int = Field(default=0, ge=0)
    reembed: int = Field(default=0, ge=0)


class _MemoryPayload(_UserPayload):
    memory_id: UUID
    kind: Literal[
        "fact", "preference", "decision", "procedure", "result", "todo", "profile", "knowledge"
    ]
    signal: Literal["useful", "wrong", "stale", "archive", "restore"] | None = None


class _MemoryReadPayload(_UserPayload):
    memory_id: UUID | None = None
    count: int | None = Field(default=None, ge=0, le=50)
    outcome: Literal["allowed", "denied"]
    reason: Literal["not_found", "forbidden", "scope_forbidden"] | None = None
    shared_scope_id: (
        Annotated[str, StringConstraints(max_length=1024), AfterValidator(_shared_scope)] | None
    ) = None


class _MemoryAccessCheckedPayload(_UserPayload):
    memory_id: UUID | None = None
    run_id: UUID | None = None
    approval_id: UUID | None = None
    category: Literal["health", "financial", "identity", "location", "third_party", "other"]
    outcome: Literal["allowed", "denied", "approval_required", "approved", "rejected"]
    protected: Literal[True] | None = None


class _ProtectedMemoryPayload(_UserPayload):
    memory_id: UUID
    category: Literal["health", "financial", "identity", "location", "third_party", "other"]


class _DailySecretPayload(_UserPayload):
    row_id: UUID
    collection_id: UUID
    fields: list[Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")]] = Field(
        max_length=40
    )


class _ImportPayload(_UserPayload):
    import_id: UUID
    status: Literal[
        "uploaded",
        "parsing",
        "preview",
        "sampling",
        "importing",
        "done",
        "cancelled",
        "failed",
        "undoing",
        "undone",
    ]


class _EpisodePayload(_UserPayload):
    episode_id: UUID
    source_kind: Literal["conversation", "run", "agent_session", "import"]
    source_id: UUID


class _MemoryWrittenPayload(_UserPayload):
    memory_id: UUID
    lineage_id: UUID
    episode_id: UUID
    action: Literal["add", "reinforce", "update", "supersede", "expire"]
    replacement_id: UUID | None = None


class _RefPayload(_UserPayload):
    ref_id: UUID
    kind: Literal["record", "memory", "scope", "url"]


class _ProviderPayload(_UserPayload):
    account_id: UUID
    adapter: Literal[
        "openai_compat", "openai", "deepseek", "opencode_go", "anthropic", "cloudflare"
    ]


class _BotPayload(_UserPayload):
    bot_id: UUID


class _InboxPayload(_UserPayload):
    reason: Literal["received", "updated", "settings"]


class _TaskPayload(_UserPayload):
    task_id: UUID
    bot_id: UUID
    status: Literal["queued", "running", "waiting", "paused", "done", "failed", "cancelled"]


class _WorkflowPayload(_UserPayload):
    workflow_id: UUID
    workflow_run_id: UUID | None = None
    node_id: str | None = None
    attempt: int | None = None
    status: str | None = None


class _TriggerPayload(_UserPayload):
    trigger_id: UUID
    bot_id: UUID
    task_id: UUID | None = None
    outcome: Literal["queued", "failed", "done", "cancelled", "skipped"] | None = None


class _FencedPayload(_UserPayload):
    device_id: UUID
    run_id: UUID
    lease_epoch: int = Field(ge=0)


class _RunPayload(_UserPayload):
    task_id: UUID
    bot_id: UUID
    run_id: UUID
    status: Literal["running", "waiting", "paused", "done", "failed", "cancelled", "lost"]


class _ConversationPayload(_UserPayload):
    conversation_id: UUID


class _MessagePayload(_UserPayload):
    conversation_id: UUID
    message_id: UUID
    status: Literal["streaming", "complete", "failed", "redacted"]


class _MessageDeltaPayload(_MessagePayload):
    start: int = Field(ge=0)
    end: int = Field(ge=1)


class _SummaryPayload(_ConversationPayload):
    summary_id: UUID
    upto_message_id: UUID
    kind: Literal["idle", "manual", "rolling"]


class _LimitPayload(_UserPayload):
    limit_id: UUID


class _ResearchPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    id: UUID


class _PaperParsePayload(_ResearchPayload):
    status: Literal["pending", "parsing", "ready", "failed"]
    stage: Literal["queued", "fetch", "extract", "structure", "save"]
    progress: float = Field(ge=0, le=1)


class _PaperAssistPayload(_ResearchPayload):
    task: Literal["keys", "translate"]
    status: Literal["running", "done", "failed"]


class _EndedResearchRun(_ResearchPayload):
    end_reason: Literal[
        "finished", "failed", "crashed", "stopped_by_user", "stopped_by_rule", "stopped_by_bot"
    ]


class _ConnectorEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    connector_id: UUID
    version: int = Field(ge=1, strict=True)
    operation: Literal["created", "updated", "refreshed", "deleted"]


class _BotConnectorEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    bot_id: UUID
    connector_id: UUID
    grant_id: UUID
    operation: Literal["created", "replaced", "revoked"]


class _ConnectorToolChange(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    connector_id: UUID
    version: int = Field(ge=1, strict=True)
    operation: Literal["tools_changed"]
    change_id: UUID
    added: int = Field(ge=0, le=200, strict=True)
    removed: int = Field(ge=0, le=200, strict=True)
    changed: int = Field(ge=0, le=200, strict=True)


class _QueueChange(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    revision: int = Field(ge=0, strict=True)


_EVENT_MODELS: Mapping[str, type[BaseModel]] = MappingProxyType(
    {
        "connector.changed": _ConnectorEvent,
        "connector.tools_changed": _ConnectorToolChange,
        "bot.connector.changed": _BotConnectorEvent,
        "user.registered": _UserPayload,
        "user.verified": _UserPayload,
        "user.approved": _UserPayload,
        "user.suspended": _UserPayload,
        "user.reactivated": _UserPayload,
        "user.promoted": _UserPayload,
        "user.demoted": _UserPayload,
        "user.mfa_reset": _UserPayload,
        "user.deleted": _UserPayload,
        "user.deletion_requested": _UserPayload,
        "user.deletion_cancelled": _UserPayload,
        "login.succeeded": _LoginPayload,
        "login.failed": _AccessPayload,
        "account.locked": _AccessPayload,
        "session.created": _SessionPayload,
        "session.revoked": _SessionPayload,
        "credential.added": _CredentialPayload,
        "credential.removed": _CredentialPayload,
        "credential.counter_rejected": _CredentialPayload,
        "password.changed": _UserPayload,
        "password.reset": _UserPayload,
        "password.reset_link_issued": _UserPayload,
        "email.changed": _UserPayload,
        "token.created": _TokenPayload,
        "token.revoked": _TokenPayload,
        "device.enrollment_token.created": _EnrollmentPayload,
        "device.enrolled": _DevicePayload,
        "device.online": _DevicePayload,
        "device.offline": _DevicePayload,
        "device.inventory_changed": _DevicePayload,
        "device.updated": _DevicePayload,
        "device.revoked": _DevicePayload,
        "device.remote_started": _RemotePayload,
        "device.remote_ended": _RemotePayload,
        "invitation.created": _InvitationPayload,
        "invitation.redeemed": _InvitationPayload,
        "invitation.confirmed": _InvitationPayload,
        "guest.job": _GuestJobPayload,
        "grant.created": _GrantPayload,
        "grant.changed": _GrantPayload,
        "grant.revoked": _GrantPayload,
        "instance.settings_changed": _InstanceSettingsPayload,
        "registration.invite_issued": _RegistrationInvitePayload,
        "registration.invite_revoked": _RegistrationInvitePayload,
        "access.denied": _DeniedPayload,
        "group.created": _GroupPayload,
        "group.renamed": _GroupPayload,
        "group.member_added": _GroupPayload,
        "group.member_role_changed": _GroupPayload,
        "group.member_removed": _GroupPayload,
        "scope.created": _ScopePayload,
        "scope.updated": _ScopePayload,
        "permission.decided": _PermissionPayload,
        "approval.requested": _ApprovalPayload,
        "approval.decided": _ApprovalPayload,
        "approval.expired": _ApprovalPayload,
        "document.snapshot": _SnapshotPayload,
        "comment.created": _CommentPayload,
        "comment.updated": _CommentPayload,
        "comment.resolved": _CommentPayload,
        "comment.deleted": _CommentPayload,
        "library.item_created": _LibraryPayload,
        "library.item_updated": _LibraryPayload,
        "library.item_deleted": _LibraryPayload,
        "record.created": _RecordPayload,
        "record.updated": _RecordPayload,
        "record.deleted": _RecordPayload,
        "record.linked": _RecordPayload,
        "record.unlinked": _RecordPayload,
        "memory.shared": _SharedMemoryPayload,
        "memory.proposal.created": _SpaceProposalPayload,
        "memory.proposal.decided": _SpaceProposalPayload,
        "memory.maintained": _MaintainedPayload,
        "learning.review.due": _LearningDuePayload,
        "learning.exam.due": _ExamDuePayload,
        "memory.sensitive_requested": _MemoryRequestPayload,
        "memory.sensitive_decided": _MemoryDecisionPayload,
        "memory.created": _MemoryPayload,
        "episode.closed": _EpisodePayload,
        "import.created": _ImportPayload,
        "import.status_changed": _ImportPayload,
        "memory.updated": _MemoryPayload,
        "memory.written": _MemoryWrittenPayload,
        "memory.read": _MemoryReadPayload,
        "memory.access_checked": _MemoryAccessCheckedPayload,
        "memory.protected_created": _ProtectedMemoryPayload,
        "memory.protected_forgotten": _ProtectedMemoryPayload,
        "daily.secret.revealed": _DailySecretPayload,
        "memory.retracted": _MemoryPayload,
        "memory.feedback": _MemoryPayload,
        "ref.created": _RefPayload,
        "ref.pinned": _RefPayload,
        "ref.unpinned": _RefPayload,
        "provider.created": _ProviderPayload,
        "provider.updated": _ProviderPayload,
        "provider.deleted": _ProviderPayload,
        "usage.limit_created": _LimitPayload,
        "usage.limit_updated": _LimitPayload,
        "usage.limit_deleted": _LimitPayload,
        "bot.created": _BotPayload,
        "bot.updated": _BotPayload,
        "bot.paused": _BotPayload,
        "bot.resumed": _BotPayload,
        "notification.changed": _InboxPayload,
        "task.created": _TaskPayload,
        "task.updated": _TaskPayload,
        "run.started": _RunPayload,
        "run.progress": _RunPayload,
        "outbox.fenced": _FencedPayload,
        "outbox.adopted": _FencedPayload,
        "workflow.created": _WorkflowPayload,
        "workflow.updated": _WorkflowPayload,
        "workflow.deleted": _WorkflowPayload,
        "workflow.run_started": _WorkflowPayload,
        "workflow.step_changed": _WorkflowPayload,
        "workflow.run_ended": _WorkflowPayload,
        "trigger.created": _TriggerPayload,
        "trigger.updated": _TriggerPayload,
        "trigger.fired": _TriggerPayload,
        "trigger.disabled": _TriggerPayload,
        "trigger.deleted": _TriggerPayload,
        "trigger.settled": _TriggerPayload,
        "run.ended": _RunPayload,
        "conversation.created": _ConversationPayload,
        "conversation.updated": _ConversationPayload,
        "message.created": _MessagePayload,
        "message.delta": _MessageDeltaPayload,
        "message.updated": _MessagePayload,
        "message.completed": _MessagePayload,
        "exp.run.started": _ResearchPayload,
        "exp.run.stage": _ResearchPayload,
        "exp.run.check": _ResearchPayload,
        "exp.run.error": _ResearchPayload,
        "exp.run.nonfinite": _ResearchPayload,
        "exp.run.stalled": _ResearchPayload,
        "exp.run.stopped": _ResearchPayload,
        "exp.run.finished": _ResearchPayload,
        "exp.run.custom": _ResearchPayload,
        "exp.run.best": _ResearchPayload,
        "exp.run.plateau": _ResearchPayload,
        "exp.run.evaluated": _ResearchPayload,
        "exp.run.checkpoint": _ResearchPayload,
        "exp.run.artifact": _ResearchPayload,
        "exp.run.phase": _ResearchPayload,
        "exp.run.resumed": _ResearchPayload,
        "exp.run.note": _ResearchPayload,
        "exp.run.alert": _ResearchPayload,
        "exp.run.attention": _ResearchPayload,
        "exp.queue.dispatched": _ResearchPayload,
        "exp.queue.failed_to_start": _ResearchPayload,
        "exp.queue.held": _ResearchPayload,
        "exp.gpu.freed": _ResearchPayload,
        "exp.gpu.busy": _ResearchPayload,
        "exp.device.offline": _ResearchPayload,
        "research.auto.fired": _ResearchPayload,
        "research.idea.changed": _ResearchPayload,
        "research.variant.changed": _ResearchPayload,
        "research.run.ended": _EndedResearchRun,
        "research.queue.changed": _QueueChange,
        "research.queue.dispatched": _ResearchPayload,
        "research.test_eval.requested": _ResearchPayload,
        "research.test_eval.completed": _ResearchPayload,
        "research.finding.changed": _ResearchPayload,
        "research.baseline.changed": _ResearchPayload,
        "research.doc.revised": _ResearchPayload,
        "research.report.ready": _ResearchPayload,
        "research.run.changed": _ResearchPayload,
        "research.claim.changed": _ResearchPayload,
        "research.board.changed": _ResearchPayload,
        "research.candidate.changed": _ResearchPayload,
        "research.reminder.changed": _ResearchPayload,
        "research.snapshot.stale": _ResearchPayload,
        "paper.assist.updated": _PaperAssistPayload,
        "paper.parse.updated": _PaperParsePayload,
        "summary.created": _SummaryPayload,
    }
)
EVENT_SCHEMAS: Mapping[str, dict[str, JsonValue]] = MappingProxyType(
    {name: model.model_json_schema() for name, model in _EVENT_MODELS.items()}
)


def validate_event_payload(
    event_type: str, payload: Mapping[str, JsonValue]
) -> dict[str, JsonValue]:
    """Drop recognizable secret fields and return only schema-validated JSON metadata."""

    model = _EVENT_MODELS.get(event_type)
    if model is None:
        raise EventValidationError("Unregistered audit event type")
    sanitized: dict[str, JsonValue] = {}
    for key, value in payload.items():
        if not isinstance(key, str):
            raise EventValidationError("Invalid audit event payload")
        # A permitted credential identifier is an opaque UUID, not credential material.
        if key in model.model_fields or not is_sensitive_field(key):
            sanitized[key] = value
    try:
        return model.model_validate(sanitized).model_dump(mode="json", exclude_none=True)
    except ValidationError:
        raise EventValidationError("Invalid audit event payload") from None
