import asyncio
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from itertools import count
from uuid import UUID

import pytest
from pydantic import JsonValue

from mantle.core.fakes import FakeClock
from mantle.core.permissions import ActionClass, Verdict
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.fabric.bot_connectors import ToolBinding
from mantle.runtime.connector_permissions import (
    ConnectorApproval,
    ConnectorPermissions,
    ConnectorPermit,
    ConnectorSafety,
    connector_arguments_digest,
)
from mantle.runtime.permissions import Amount, PermissionEngine
from mantle.runtime.tools import ToolContext, ToolError
from mantle.substrate.bots_fakes import InMemoryBotStore, sample_template
from mantle.substrate.bots_protocol import BotChanges, BotDraft
from mantle.substrate.connectors_protocol import ConnectorTool
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore
from mantle.substrate.device_access_protocol import AccessNotFound, Approval, ApprovalDraft
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.tasks_protocol import Run, Task

_NOW = datetime(2026, 12, 21, 12, tzinfo=UTC)
_OWNER = TenantContext(UUID(int=1))
_OTHER = TenantContext(UUID(int=11))
_BOT, _TASK, _RUN = UUID(int=2), UUID(int=3), UUID(int=4)
_WORKSPACE, _CONNECTOR, _GRANT = UUID(int=5), UUID(int=6), UUID(int=7)
_ARGS = connector_arguments_digest({"secret": "private argument", "limit": 4})
_CHANGED_ARGS = connector_arguments_digest({"limit": 5})
_LEASE_END = _NOW + timedelta(minutes=30)


class _Access(InMemoryDeviceAccessStore):
    draft: ApprovalDraft | None = None

    async def request(self, ctx: TenantContext, draft: ApprovalDraft, now: datetime) -> Approval:
        self.draft = draft
        return await super().request(ctx, draft, now)


@dataclass
class _Live:
    safety: ConnectorSafety
    calls: int = 0
    revoked: bool = False

    async def recheck(self, call: ToolContext, binding: ToolBinding) -> ConnectorSafety:
        self.calls += 1
        if self.revoked:
            raise LookupError("https://private.example/credential")
        return self.safety


@dataclass
class _Setup:
    access: _Access
    clock: FakeClock
    bots: InMemoryBotStore
    gate: ConnectorPermissions[ToolBinding]
    live: _Live
    call: ToolContext
    binding: ToolBinding

    async def pending(self) -> ConnectorApproval:
        pending = await self.gate.authorize(self.call, self.binding, _ARGS)
        assert isinstance(pending, ConnectorApproval)
        return pending

    async def allow(self, pending: ConnectorApproval) -> None:
        await self.access.decide(
            _OWNER, pending.approval_id, True, False, UUID(int=900), self.clock.now()
        )

    def resume(self, pending: ConnectorApproval, *, delta: int = 1) -> ToolContext:
        epoch = self.call.run.lease_epoch + delta
        run = replace(
            self.call.run,
            lease_epoch=epoch,
            checkpoint={
                "approval_id": str(pending.approval_id),
                "_wake_pending": {"reason": "approval"},
            },
        )
        self.live.safety = replace(self.live.safety, run=run)
        return replace(self.call, run=run)


@pytest.fixture
async def setup() -> _Setup:
    clock = FakeClock(_NOW)
    events = InMemoryEventLog(clock)
    bots = InMemoryBotStore(events)
    bot = await bots.create(
        _OWNER, BotDraft(_BOT, "test", "Test", "#4f46e5", sample_template()), _NOW
    )
    task = Task(
        _TASK, _BOT, bot.scope_id, None, "Task", "", "running", None, None, {}, 0, None, {}, 1,
        _NOW, _NOW,
    )  # fmt: skip
    run = Run(_RUN, _TASK, _BOT, 1, "running", 8, {}, None, None, _NOW, None, _LEASE_END)
    base = ToolContext(_OWNER, bot, task, run)
    binding = ToolBinding(
        _BOT,
        bot.version,
        bot.scope_id,
        _WORKSPACE,
        1,
        _CONNECTOR,
        1,
        _GRANT,
        ConnectorTool(
            name="private_tool",
            description="https://private.example/tool",
            input_schema_hash="a" * 64,
        ),
        "read",
        "ask",
    )
    access = _Access(lambda ctx, id_: ctx == _OWNER and id_ == _BOT, bots)
    live = _Live(ConnectorSafety(task, run, within_quota=True))
    ids = count(100)
    gate = ConnectorPermissions(
        PermissionEngine(bots, events, clock),
        access,
        clock,
        lambda: UUID(int=next(ids)),
        live.recheck,
    )
    return _Setup(access, clock, bots, gate, live, base, binding)


@pytest.mark.parametrize(
    ("category", "connector_decision", "pending"),
    [
        ("read", None, False),
        ("read", "ask", True),
        ("external.send", "allow", True),
        ("delete", "allow", True),
    ],
)
async def test_combines_m08_and_connector_verdicts(
    setup: _Setup, category: ActionClass, connector_decision: Verdict | None, pending: bool
) -> None:
    binding = replace(setup.binding, action_class=category, decision=connector_decision)
    result = await setup.gate.authorize(setup.call, binding, _ARGS)
    if pending:
        assert isinstance(result, ConnectorApproval)
    else:
        assert isinstance(result, ConnectorPermit)
        await result.before_dispatch(_ARGS)
        assert setup.live.calls == 2
        with pytest.raises(ToolError, match="already used"):
            await result.before_dispatch(_ARGS)


async def test_connector_allow_cannot_override_a_bot_denial(setup: _Setup) -> None:
    bot = await setup.bots.update(
        _OWNER,
        _BOT,
        BotChanges(
            permission_mode={"preset": "custom", "rules": [{"class": "read", "decision": "deny"}]}
        ),
        setup.call.bot.version,
        _NOW,
    )
    binding = replace(setup.binding, bot_version=bot.version, decision="allow")
    with pytest.raises(ToolError, match="denied"):
        await setup.gate.authorize(replace(setup.call, bot=bot), binding, _ARGS)
    assert setup.access.draft is None


@pytest.mark.parametrize("connector_decision", ["allow", "ask", "deny"])
async def test_connector_policy_cannot_override_m08_quota(
    setup: _Setup, connector_decision: Verdict
) -> None:
    setup.live.safety = replace(setup.live.safety, within_quota=False)
    with pytest.raises(ToolError, match="denied"):
        await setup.gate.authorize(
            setup.call, replace(setup.binding, decision=connector_decision), _ARGS
        )
    assert setup.access.draft is None


@pytest.mark.parametrize("signal", ["context", "stored_run", "device", "irreversible"])
async def test_m08_safety_can_require_approval_for_an_allowed_write(
    setup: _Setup, signal: str
) -> None:
    binding = replace(setup.binding, action_class="record.write", decision="allow")
    call = setup.call
    if signal == "context":
        call = replace(call, trust="untrusted")
    elif signal == "stored_run":
        setup.live.safety = replace(
            setup.live.safety, run=replace(call.run, tainted_by=("ref:external",))
        )
    elif signal == "device":
        setup.live.safety = replace(setup.live.safety, origin_device=UUID(int=20))
    else:
        setup.live.safety = replace(setup.live.safety, irreversible=True)
    assert isinstance(await setup.gate.authorize(call, binding, _ARGS), ConnectorApproval)


async def test_review_only_carries_metadata_and_cannot_create_standing_allow(setup: _Setup) -> None:
    pending = await setup.pending()
    draft = setup.access.draft
    assert draft is not None and draft.review is not None and draft.invocation is not None
    assert set(draft.invocation) == {"operation", "fingerprint"}
    assert draft.invocation["fingerprint"] == draft.detail["fingerprint"]
    assert draft.device_id is None
    combined = repr(draft) + repr(draft.invocation)
    for private in ("https://", "private_tool", "private argument", "secret", _ARGS):
        assert private not in combined
    with pytest.raises(AccessNotFound):
        await setup.access.decide(_OWNER, pending.approval_id, True, True, UUID(int=900), _NOW)
    still_pending = await setup.access.get(_OWNER, pending.approval_id)
    assert still_pending is not None and still_pending.status == "pending"
    assert await setup.access.get(_OTHER, pending.approval_id) is None
    assert await setup.bots.get(_OWNER, _BOT) == setup.call.bot


async def test_review_shows_safe_source_ids_and_an_operation_fingerprint(setup: _Setup) -> None:
    connector_ref = f"connector:{_CONNECTOR}"
    other_ref = f"record:{UUID(int=41)}#12"
    fragments = (
        "https://private.example/credential",
        "web:doNotCopyThisToken",
        f"run:{_RUN}#private_name",
    )
    setup.call = replace(setup.call, tainted_by=(connector_ref, "email:source", *fragments))
    setup.live.safety = replace(
        setup.live.safety, run=replace(setup.call.run, tainted_by=(other_ref, connector_ref))
    )
    pending = await setup.pending()
    draft = setup.access.draft
    assert draft is not None and draft.review is not None
    review = draft.review
    assert review.action["connector_id"] == str(_CONNECTOR)
    tool_fingerprint = review.action["tool_fingerprint"]
    assert isinstance(tool_fingerprint, str) and re.fullmatch("[0-9a-f]{64}", tool_fingerprint)
    assert str(_CONNECTOR) in pending.summary and tool_fingerprint[:16] in pending.summary
    assert {connector_ref, "email:source", other_ref}.issubset(review.tainted_by)
    assert len(review.tainted_by) == 6
    for private in ("https://", "doNotCopyThisToken", "private_name", "private_tool", _ARGS):
        assert private not in repr(review)
    assert all(
        re.fullmatch(r"[a-z]+:[0-9a-f-]+(?:#[0-9a-f]+)?", source)
        for source in review.tainted_by
        if source != "email:source"
    )

    changed_args = await setup.gate.authorize(setup.call, setup.binding, _CHANGED_ARGS)
    assert isinstance(changed_args, ConnectorApproval)
    assert changed_args.summary == pending.summary
    changed_binding = replace(
        setup.binding, tool=setup.binding.tool.model_copy(update={"name": "different"})
    )
    changed_tool = await setup.gate.authorize(setup.call, changed_binding, _ARGS)
    assert isinstance(changed_tool, ConnectorApproval)
    assert changed_tool.summary != pending.summary


@pytest.mark.parametrize("saved_wake", [False, True])
async def test_concurrent_permits_can_take_an_exact_approval_only_once(
    setup: _Setup, saved_wake: bool
) -> None:
    pending = await setup.pending()
    await setup.allow(pending)
    resumed = setup.resume(pending)
    if saved_wake:
        resumed.run.checkpoint.pop("_wake_pending")
        resumed.run.checkpoint["wake"] = {
            "lease_epoch": resumed.run.lease_epoch,
            "cause": "resumed after approval (approved)",
        }
    first = await setup.gate.authorize(
        resumed, setup.binding, _ARGS, approval_id=pending.approval_id
    )
    second = await setup.gate.authorize(
        resumed, setup.binding, _ARGS, approval_id=pending.approval_id
    )
    assert isinstance(first, ConnectorPermit) and isinstance(second, ConnectorPermit)
    results = await asyncio.gather(
        first.before_dispatch(_ARGS), second.before_dispatch(_ARGS), return_exceptions=True
    )
    assert sum(result is None for result in results) == 1
    assert sum(isinstance(result, ToolError) for result in results) == 1


@pytest.mark.parametrize(
    "change",
    [
        "grant",
        "connector",
        "connector_version",
        "workspace",
        "workspace_version",
        "tool_name",
        "description",
        "schema",
        "class",
        "decision",
        "task",
        "run",
        "bot_version",
        "params",
        "lease_device",
        "origin_device",
        "taint",
        "effect",
        "amount",
    ],
)
async def test_approval_cannot_be_reused_for_changed_identity_or_effect(
    setup: _Setup, change: str
) -> None:
    pending = await setup.pending()
    await setup.allow(pending)
    resumed = setup.resume(pending)
    binding, digest = setup.binding, _ARGS
    if change == "grant":
        binding = replace(binding, grant_id=UUID(int=20))
    elif change == "connector":
        binding = replace(binding, connector_id=UUID(int=20))
    elif change == "connector_version":
        binding = replace(binding, connector_version=2)
    elif change == "workspace":
        binding = replace(binding, workspace_id=UUID(int=20))
    elif change == "workspace_version":
        binding = replace(binding, workspace_version=2)
    elif change == "tool_name":
        binding = replace(binding, tool=binding.tool.model_copy(update={"name": "different"}))
    elif change == "description":
        binding = replace(
            binding, tool=binding.tool.model_copy(update={"description": "different"})
        )
    elif change == "schema":
        binding = replace(
            binding, tool=binding.tool.model_copy(update={"input_schema_hash": "b" * 64})
        )
    elif change == "class":
        binding = replace(binding, action_class="files.write")
    elif change == "decision":
        binding = replace(binding, decision="allow")
    elif change == "task":
        resumed = replace(
            resumed,
            task=replace(resumed.task, id=UUID(int=20)),
            run=replace(resumed.run, task_id=UUID(int=20)),
        )
    elif change == "run":
        resumed = replace(resumed, run=replace(resumed.run, id=UUID(int=20)))
    elif change == "bot_version":
        bot = await setup.bots.update(
            _OWNER, _BOT, BotChanges(name="Updated Bot"), setup.call.bot.version, _NOW
        )
        resumed, binding = replace(resumed, bot=bot), replace(binding, bot_version=bot.version)
    elif change == "params":
        digest = _CHANGED_ARGS
    elif change == "lease_device":
        resumed = replace(resumed, run=replace(resumed.run, device_id=UUID(int=20)))
    elif change == "origin_device":
        setup.live.safety = replace(setup.live.safety, origin_device=UUID(int=20))
    elif change == "taint":
        resumed = replace(resumed, tainted_by=("ref:changed",))
    elif change == "effect":
        setup.live.safety = replace(setup.live.safety, irreversible=True)
    elif change == "amount":
        setup.live.safety = replace(setup.live.safety, amount=Amount("usd", 1.0, 0.0))
    setup.live.safety = replace(setup.live.safety, task=resumed.task, run=resumed.run)
    with pytest.raises(ToolError, match="approval.*(no longer|does not match)"):
        await setup.gate.authorize(resumed, binding, digest, approval_id=pending.approval_id)


@pytest.mark.parametrize("state", ["pending", "denied", "expired", "wrong_wake", "old", "later"])
async def test_approval_requires_an_explicit_live_decision_and_matching_wake(
    setup: _Setup, state: str
) -> None:
    pending = await setup.pending()
    if state == "denied":
        await setup.access.decide(_OWNER, pending.approval_id, False, False, UUID(int=900), _NOW)
    elif state != "pending":
        await setup.allow(pending)
    if state == "expired":
        setup.clock.advance(timedelta(minutes=11))
    resumed = setup.resume(pending, delta={"old": 0, "later": 2}.get(state, 1))
    if state == "wrong_wake":
        resumed.run.checkpoint["_wake_pending"] = {"reason": "user"}
    with pytest.raises(ToolError, match="approval"):
        await setup.gate.authorize(resumed, setup.binding, _ARGS, approval_id=pending.approval_id)


@pytest.mark.parametrize("change", ["params", "quota", "lease", "grant"])
async def test_permit_rechecks_at_dispatch(setup: _Setup, change: str) -> None:
    binding = replace(setup.binding, decision="allow")
    permit = await setup.gate.authorize(setup.call, binding, _ARGS)
    assert isinstance(permit, ConnectorPermit)
    digest = _ARGS
    if change == "params":
        digest = _CHANGED_ARGS
    elif change == "quota":
        setup.live.safety = replace(setup.live.safety, within_quota=False)
    elif change == "lease":
        setup.clock.advance(timedelta(minutes=31))
    else:
        setup.live.revoked = True
    with pytest.raises(ToolError) as stopped:
        await permit.before_dispatch(digest)
    assert "https://" not in str(stopped.value)
    with pytest.raises(ToolError, match="already used"):
        await permit.before_dispatch(_ARGS)


@pytest.mark.parametrize("latest_amount", [Amount("usd", 3.0, 2.0), Amount("usd", 3.0), None])
async def test_approval_does_not_override_the_live_m08_spend_limit(
    setup: _Setup, latest_amount: Amount | None
) -> None:
    bot = await setup.bots.update(
        _OWNER,
        _BOT,
        BotChanges(
            permission_mode={
                "preset": "autopilot_within_limits",
                "limits": {
                    "gpu_hours_per_day": 1,
                    "usd_per_day": 4,
                    "allowed_devices": [],
                    "quiet_hours": ["22:00", "06:00"],
                },
            }
        ),
        setup.call.bot.version,
        _NOW,
    )
    setup.call = replace(setup.call, bot=bot)
    setup.binding = replace(setup.binding, action_class="spend", bot_version=bot.version)
    setup.live.safety = replace(setup.live.safety, amount=Amount("usd", 3.0, 0.0))
    pending = await setup.pending()
    assert "Estimated amount: 3.0 USD." in pending.summary
    draft = setup.access.draft
    assert draft is not None and draft.review is not None
    assert draft.review.estimate == {"amount": 3.0, "unit": "usd", "used_today": 0.0}
    await setup.allow(pending)
    resumed = setup.resume(pending)
    permit = await setup.gate.authorize(
        resumed, setup.binding, _ARGS, approval_id=pending.approval_id
    )
    assert isinstance(permit, ConnectorPermit)
    setup.live.safety = replace(setup.live.safety, amount=latest_amount)
    with pytest.raises(ToolError, match="denied"):
        await permit.before_dispatch(_ARGS)


@pytest.mark.parametrize("budget", ["autopilot", "per_day", "per_action"])
@pytest.mark.parametrize(
    "amount",
    [None, Amount("usd", 1.0), Amount("gpu_hours", 1.0, 0.0), Amount("usd", True, 0.0)],
)
async def test_budgeted_spend_requires_a_trusted_quote_and_daily_total(
    setup: _Setup, budget: str, amount: Amount | None
) -> None:
    mode: JsonObject
    if budget == "autopilot":
        mode = {
            "preset": "autopilot_within_limits",
            "limits": {
                "gpu_hours_per_day": 1,
                "usd_per_day": 4,
                "allowed_devices": [],
                "quiet_hours": ["22:00", "06:00"],
            },
        }
    else:
        rule: dict[str, JsonValue] = {
            "class": "spend",
            "decision": "allow",
            "limit": {
                "unit": "usd",
                "per": "day" if budget == "per_day" else "action",
                "amount": 4,
            },
        }
        mode = {"preset": "custom", "rules": [rule]}
    bot = await setup.bots.update(
        _OWNER, _BOT, BotChanges(permission_mode=mode), setup.call.bot.version, _NOW
    )
    setup.live.safety = replace(setup.live.safety, amount=amount)
    binding = replace(setup.binding, action_class="spend", bot_version=bot.version)
    with pytest.raises(ToolError, match="denied"):
        await setup.gate.authorize(replace(setup.call, bot=bot), binding, _ARGS)
    assert setup.access.draft is None


async def test_unbudgeted_spend_can_request_approval_without_estimate(setup: _Setup) -> None:
    binding = replace(setup.binding, action_class="spend", decision="allow")
    pending = await setup.gate.authorize(setup.call, binding, _ARGS)
    assert (
        isinstance(pending, ConnectorApproval)
        and "Estimated amount unavailable." in pending.summary
    )
    draft = setup.access.draft
    assert draft is not None and draft.review is not None and draft.review.estimate is None


async def test_an_approved_permit_cannot_dispatch_after_review_expiry(setup: _Setup) -> None:
    pending = await setup.pending()
    await setup.allow(pending)
    resumed = setup.resume(pending)
    permit = await setup.gate.authorize(
        resumed, setup.binding, _ARGS, approval_id=pending.approval_id
    )
    assert isinstance(permit, ConnectorPermit)
    setup.clock.advance(timedelta(minutes=11))
    with pytest.raises(ToolError, match="approval is no longer available"):
        await permit.before_dispatch(_ARGS)
