from uuid import UUID

import pytest
from pydantic import JsonValue

from mantle.core.redaction import redact_text
from mantle.substrate.event_types import EVENT_SCHEMAS, EventValidationError, validate_event_payload
from mantle.substrate.events_protocol import EventActor, EventDraft
from mantle.substrate.protocol import Owner

_REFERENCE = "019be5b9-704a-781e-8430-30a86548d3dc"


def test_connector_events_carry_only_identifiers_and_counts() -> None:
    event: dict[str, JsonValue] = {"connector_id": _REFERENCE, "operation": "created", "version": 1}
    assert validate_event_payload("connector.changed", event) == event
    updated: dict[str, JsonValue] = {
        **event,
        "operation": "tools_changed",
        "change_id": _REFERENCE,
        "added": 2,
        "removed": 0,
        "changed": 1,
    }
    assert validate_event_payload("connector.tools_changed", updated) == updated
    for field in ("body", "secret", "authorization"):
        assert (
            validate_event_payload("connector.tools_changed", {**updated, field: "private"})
            == updated
        )
    for field in ("endpoint", "tool_parameters", "description", "url"):
        with pytest.raises(EventValidationError):
            validate_event_payload("connector.tools_changed", {**updated, field: "untrusted"})
    with pytest.raises(EventValidationError):
        validate_event_payload("connector.tools_changed", {**updated, "changed": 201})


@pytest.mark.parametrize("operation", ["created", "replaced", "revoked"])
def test_grant_audit_exposes_only_resource_ids_and_operation(operation: str) -> None:
    kind = "bot.connector.changed"
    payload: dict[str, JsonValue] = {
        "bot_id": _REFERENCE,
        "connector_id": _REFERENCE,
        "grant_id": _REFERENCE,
        "operation": operation,
    }
    assert validate_event_payload(kind, payload) == payload
    for key in ("endpoint", "tool_parameters", "tools", "url", "result"):
        with pytest.raises(EventValidationError):
            validate_event_payload(kind, {**payload, key: "untrusted"})
    for key in payload:
        with pytest.raises(EventValidationError):
            validate_event_payload(kind, {**payload, key: "invalid"})


def test_m26_event_types_have_closed_json_schemas() -> None:
    assert set(EVENT_SCHEMAS) == {
        "connector.changed",
        "bot.connector.changed",
        "connector.tools_changed",
        "learning.exam.due",
        "user.registered",
        "user.verified",
        "user.approved",
        "user.suspended",
        "user.reactivated",
        "user.promoted",
        "user.demoted",
        "user.deletion_requested",
        "user.deletion_cancelled",
        "user.mfa_reset",
        "user.deleted",
        "login.succeeded",
        "login.failed",
        "account.locked",
        "session.created",
        "session.revoked",
        "credential.added",
        "credential.removed",
        "credential.counter_rejected",
        "password.changed",
        "password.reset",
        "password.reset_link_issued",
        "email.changed",
        "token.created",
        "token.revoked",
        "device.enrollment_token.created",
        "device.enrolled",
        "device.online",
        "device.offline",
        "device.inventory_changed",
        "device.updated",
        "device.revoked",
        "invitation.created",
        "invitation.redeemed",
        "invitation.confirmed",
        "guest.job",
        "grant.created",
        "grant.changed",
        "grant.revoked",
        "instance.settings_changed",
        "registration.invite_issued",
        "registration.invite_revoked",
        "access.denied",
        "group.created",
        "group.renamed",
        "group.member_added",
        "group.member_role_changed",
        "group.member_removed",
        "scope.created",
        "scope.updated",
        "permission.decided",
        "approval.requested",
        "approval.decided",
        "approval.expired",
        "document.snapshot",
        "comment.created",
        "comment.updated",
        "comment.resolved",
        "comment.deleted",
        "library.item_created",
        "library.item_updated",
        "library.item_deleted",
        "record.created",
        "record.updated",
        "record.deleted",
        "record.linked",
        "record.unlinked",
        "memory.created",
        "memory.sensitive_requested",
        "memory.sensitive_decided",
        "learning.review.due",
        "memory.updated",
        "memory.shared",
        "memory.proposal.created",
        "memory.proposal.decided",
        "memory.maintained",
        "memory.written",
        "memory.read",
        "memory.access_checked",
        "memory.protected_created",
        "daily.secret.revealed",
        "memory.protected_forgotten",
        "memory.retracted",
        "memory.feedback",
        "episode.closed",
        "import.created",
        "import.status_changed",
        "ref.created",
        "ref.pinned",
        "ref.unpinned",
        "provider.created",
        "provider.updated",
        "provider.deleted",
        "usage.limit_created",
        "usage.limit_updated",
        "usage.limit_deleted",
        "bot.created",
        "bot.updated",
        "bot.paused",
        "bot.resumed",
        "notification.changed",
        "task.created",
        "task.updated",
        "run.started",
        "run.progress",
        "outbox.adopted",
        "outbox.fenced",
        "workflow.created",
        "workflow.updated",
        "workflow.deleted",
        "workflow.run_started",
        "workflow.step_changed",
        "workflow.run_ended",
        "trigger.created",
        "trigger.updated",
        "trigger.fired",
        "trigger.disabled",
        "trigger.deleted",
        "trigger.settled",
        "run.ended",
        "conversation.created",
        "conversation.updated",
        "message.created",
        "message.delta",
        "message.updated",
        "message.completed",
        "exp.run.started",
        "exp.run.stage",
        "exp.run.check",
        "exp.run.error",
        "exp.run.nonfinite",
        "exp.run.stalled",
        "exp.run.stopped",
        "exp.run.finished",
        "exp.run.custom",
        "exp.run.best",
        "exp.run.plateau",
        "exp.run.evaluated",
        "exp.run.checkpoint",
        "exp.run.artifact",
        "exp.run.phase",
        "exp.run.resumed",
        "exp.run.note",
        "exp.run.alert",
        "exp.run.attention",
        "exp.queue.dispatched",
        "exp.queue.failed_to_start",
        "device.remote_started",
        "device.remote_ended",
        "exp.queue.held",
        "exp.gpu.freed",
        "exp.gpu.busy",
        "exp.device.offline",
        "research.auto.fired",
        "research.idea.changed",
        "research.variant.changed",
        "research.run.ended",
        "research.queue.changed",
        "research.queue.dispatched",
        "research.test_eval.requested",
        "research.test_eval.completed",
        "research.finding.changed",
        "research.baseline.changed",
        "research.doc.revised",
        "research.report.ready",
        "research.run.changed",
        "research.claim.changed",
        "research.board.changed",
        "research.candidate.changed",
        "research.reminder.changed",
        "research.snapshot.stale",
        "paper.assist.updated",
        "paper.parse.updated",
        "summary.created",
    }
    assert all(schema["additionalProperties"] is False for schema in EVENT_SCHEMAS.values())
    assert EVENT_SCHEMAS["access.denied"]["required"] == ["operation", "reason"]
    assert EVENT_SCHEMAS["group.member_added"]["required"] == ["group_id"]


def test_sensitive_fields_are_dropped_but_opaque_identifiers_are_retained() -> None:
    assert validate_event_payload(
        "token.created",
        {
            "user_id": _REFERENCE,
            "token_id": _REFERENCE,
            "token": "synthetic-secret",
            "new-password": "synthetic-password",
            "Authorization": "Bearer synthetic-auth",
            "refreshToken": "synthetic-refresh-token",
            "request_body": {"password": "synthetic-body"},
            "otp_code": "synthetic-code",
        },
    ) == {"user_id": _REFERENCE, "token_id": _REFERENCE}


@pytest.mark.parametrize(
    ("event_type", "payload", "message"),
    [
        ("synthetic-secret", {}, "Unregistered audit event type"),
        ("user.registered", {"email": "synthetic-secret"}, "Invalid audit event payload"),
        ("user.registered", {"user_id": "synthetic-secret"}, "Invalid audit event payload"),
        ("login.failed", {"user_agent_digest": "synthetic-secret"}, "Invalid audit event payload"),
        ("login.failed", {"client_ip_prefix": "192.0.2.55/24"}, "Invalid audit event payload"),
        ("login.failed", {"client_ip_prefix": "2001:db8::/24"}, "Invalid audit event payload"),
        (
            "login.failed",
            {"client_ip_prefix": "2001:db8::%synthetic-secret/48"},
            "Invalid audit event payload",
        ),
        ("access.denied", {}, "Invalid audit event payload"),
        (
            "access.denied",
            {"operation": "records.write:synthetic-secret", "reason": "forbidden"},
            "Invalid audit event payload",
        ),
        (
            "access.denied",
            {"operation": "scopes.read", "reason": "synthetic-secret"},
            "Invalid audit event payload",
        ),
    ],
)
def test_bad_audit_inputs_are_rejected_without_echoing_values(
    event_type: str, payload: dict[str, JsonValue], message: str
) -> None:
    with pytest.raises(EventValidationError, match=f"^{message}$") as caught:
        validate_event_payload(event_type, payload)
    assert "synthetic-secret" not in str(caught.value)


def test_valid_networks_are_canonical_and_a_denial_preserves_only_bounded_metadata() -> None:
    assert validate_event_payload("login.failed", {}) == {}
    assert validate_event_payload("login.succeeded", {"client_ip_prefix": "192.0.2.0/24"}) == {
        "client_ip_prefix": "192.0.2.0/24"
    }
    assert validate_event_payload(
        "access.denied",
        {
            "client_ip_prefix": "2001:0DB8:0000::/48",
            "user_agent_digest": "1" * 64,
            "operation": "events.read",
            "reason": "scope_forbidden",
            "result": "denied",
        },
    ) == {
        "client_ip_prefix": "2001:db8::/48",
        "user_agent_digest": "1" * 64,
        "operation": "events.read",
        "reason": "scope_forbidden",
        "result": "denied",
    }


def test_log_redaction_scans_compact_fields_after_benign_values() -> None:
    result = redact_text("status_code=403,token_count=2&password=synthetic-secret")
    assert result == "status_code=403,token_count=2&password=[REDACTED]"
    assert redact_text('request_body={"example":"synthetic-private-content"}') == (
        "request_body=[REDACTED]"
    )
    assert redact_text("refreshToken=synthetic-refresh-token") == "refreshToken=[REDACTED]"


@pytest.mark.parametrize("suffix", ["/mtl_pat_synthetic", "/project:valid\n", "/project:bad/.."])
def test_scope_metadata_rejects_noncanonical_values(suffix: str) -> None:
    actor = UUID(_REFERENCE)
    with pytest.raises(ValueError, match="valid path for the event owner"):
        EventDraft(
            owner=Owner.user(actor),
            actor=EventActor("user", actor),
            type="user.registered",
            payload={},
            scope_id=f"user:{actor}{suffix}",
        )
