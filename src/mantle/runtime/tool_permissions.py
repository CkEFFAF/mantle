"""Bind each native operation to the bot, resolved target and exact arguments."""

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import cast
from uuid import UUID

from pydantic import JsonValue

from mantle.core.permissions import ActionClass, Verdict
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.substrate.device_access_protocol import (
    ADMIN_ACCESS,
    SDK_ACCESS,
    ApprovalDraft,
    ApprovalUse,
    DeviceAccessStore,
    Review,
    operation_fingerprint,
)
from mantle.substrate.memory_protocol import MemoryStore
from mantle.substrate.records_protocol import RecordStore
from mantle.substrate.refs_protocol import RefStore
from mantle.substrate.workspaces_protocol import WorkspaceStore

from .memory_defaults import bind_memory
from .model import CallRef
from .permissions import ActionRequest, PermissionEngine, evaluate
from .research_policy import (
    RESEARCH_WRITES,
    REVIEWED,
    WEEKLY_WRITE,
    is_research_tool,
    research_category,
)
from .research_tools import validate_research
from .shared_memory_policy import PROPOSE_SHARED, shared_project
from .tools import DEVICE_NOTE, Tool, ToolContext, ToolError, ToolResult

_CLASSES: dict[str, ActionClass] = {
    "read": "read",
    "files.read": "read",
    "task.write": "record.write",
    "record.write": "record.write",
    "memory.write": "memory.write",
    "files.write": "files.write",
    "device.exec": "device.exec",
    "agent": "agent.elevate",
}
_DEVICE: dict[str, ActionClass] = {
    "files.list": "read",
    "files.read": "read",
    "files.write": "files.write",
    "shell.exec": "device.exec",
    "agent.run": "agent.elevate",
}


ADMIN_OFF = (
    "The owner does not allow you administrator rights on this device. Do not look for a way "
    "around it. If the work needs them, say so and tell the owner where to turn them on: "
    "设置 › Bot › 能力与权限 › 管理员权限."
)
REFUSED = (
    "The owner was asked for this during the task and did not allow it. Do not ask again and do "
    "not look for a way around it. Do what is possible without it, and say what is left."
)


@dataclass(frozen=True, slots=True)
class Check:
    use: ApprovalUse
    review: Review
    trusted: bool = False
    """The owner gave this bot full trust, so nothing about the action needs an answer."""


def _identifier(raw: object) -> UUID:
    try:
        return UUID(str(raw))
    except ValueError:
        raise ToolError("Expected an id") from None


def _memory_binding(call: ToolContext) -> JsonValue:
    if call.memory_roots is not None:
        return list(call.memory_roots)
    return call.memory_target


class ToolPermissions:
    def __init__(
        self,
        engine: PermissionEngine,
        access: DeviceAccessStore,
        clock: Clock,
        ids: IdSource,
        lifetime: int,
        records: RecordStore | None = None,
        refs: RefStore | None = None,
        memory: MemoryStore | None = None,
        *,
        workspaces: WorkspaceStore | None = None,
    ) -> None:
        self._engine = engine
        self._access = access
        self._clock = clock
        self._ids = ids
        self._lifetime = lifetime
        self._records = records
        self._refs = refs
        self._memory = memory
        self._workspaces = workspaces

    async def resume(self, call: ToolContext, approval_id: UUID) -> CallRef | None:
        private = await self._access.take_invocation(
            call.tenant, call.run, approval_id, self._clock.now()
        )
        if private is None:
            return None
        name, arguments = private.get("name"), private.get("arguments")
        if not isinstance(name, str) or not isinstance(arguments, str):
            return None
        if self._workspaces is not None and name in ("memory.recall", "memory.remember"):
            try:
                args = json.loads(arguments)
                if not isinstance(args, dict):
                    return None
                bound = await bind_memory(
                    self._workspaces, call, args, write=name == "memory.remember"
                )
            except (ValueError, RecursionError, ToolError):
                return None
            if private.get("workspace_memory") != _memory_binding(bound):
                return None
        return CallRef(f"resume_{approval_id.hex}", name, arguments)

    async def _check(
        self,
        call: ToolContext,
        category: ActionClass,
        scope: str,
        device: UUID | None,
        op: str,
        args: Mapping[str, JsonValue],
        summary: str,
        *,
        irreversible: bool = False,
        roots: tuple[tuple[str, bool], ...] = (),
    ) -> Check:
        sources = tuple(sorted(set(call.run.tainted_by) | set(call.tainted_by)))
        if call.trust == "untrusted" and not sources:
            sources = (f"run:{call.run.id}",)
        action = ActionRequest(
            call.bot.id,
            call.run.id,
            category,
            scope,
            device,
            tainted_by=sources,
            irreversible=irreversible,
            read_roots=roots,
            action=RESEARCH_WRITES.get(op),
        )
        decision = await self._engine.decide(call.tenant, action, version=call.bot.version)
        if decision.result == "deny":
            raise ToolError("The owner's bot policy does not allow this action.")
        now = self._clock.now()
        fingerprint = operation_fingerprint(
            {
                "name": op,
                "class": category,
                "scope": scope,
                "device": str(device) if device else None,
                "args": dict(args),
                "read_roots": [[root, below] for root, below in roots],
            }
        )
        review = Review(
            {
                "class": category,
                "scope": scope,
                "device": str(device) if device else None,
                "operation": op,
                "irreversible": irreversible,
                "multiple_scopes": len(roots) > 1,
                "reason": decision.reason,
                "rule": decision.rule,
                "bot_version": call.bot.version,
            },
            summary[:2000],
            now + timedelta(seconds=self._lifetime),
            sources,
        )
        use = ApprovalUse(
            call.task.id,
            op if device else "tool.execute",
            fingerprint,
            decision.result == "ask",
            call.run.id,
            now,
        )
        return Check(use, review, trusted=decision.reason == "full_trust")

    async def elevation(
        self,
        call: ToolContext,
        device: UUID,
        request: str,
        kind: str,
        description: str,
        *,
        web: bool = False,
    ) -> Check:
        """An untrusted request needs both the agent policy and its action policy.

        ``web`` is a search or a public page: the bot's own rule for the web decides, without a
        question each time (0020 §7). A rule of the owner's about agents or commands still holds.
        """
        scope = call.task.scope_id or call.bot.scope_id
        args: dict[str, JsonValue] = {"request": request, "kind": kind}
        basic = await self._check(
            call, "agent.elevate", scope, device, "agent.permission", args, description
        )
        category: ActionClass
        if kind in {"edit", "delete", "move", "write", "create"}:
            category = "files.write"
        elif kind in {"read", "search", "think"}:
            category = "read"
        else:
            category = "device.exec"
        action = await self._check(
            call,
            category,
            scope,
            device,
            "agent.permission",
            args,
            description,
            irreversible=kind == "delete",
        )
        if web:
            reading = await self._check(
                call, "web.read", scope, device, "agent.permission", args, description
            )
            rules = cast(list[JsonObject], call.bot.permission_mode.get("rules") or [])
            asked = reading.use.explicit or any(
                isinstance(at := c.review.action["rule"], int) and rules[at]["decision"] == "ask"
                for c in (basic, action)
            )
            return replace(basic, trusted=not asked)
        return replace(basic, trusted=basic.trusted and action.trusted)

    async def job(
        self,
        call: ToolContext,
        device: UUID,
        op: str,
        args: Mapping[str, JsonValue],
        step: int,
        steps: int,
        previous: UUID | None,
        uncertain: bool,
    ) -> Check:
        scope = call.task.scope_id or call.bot.scope_id
        moving = previous is not None and previous != device
        execution = args.get("container") or "host process"
        summary = f"{op} · {execution} · step {step + 1}/{steps} · {device} · SHA256 {operation_fingerprint(args)[:12]}"
        if moving:
            summary += f" · moving from {previous}"
        if uncertain:
            summary += " · prior outcome unknown, retry may duplicate side effects"
        category: ActionClass = "job.launch" if op == "compute.job" else "device.exec"
        extra: list[ActionClass] = []
        if category == "job.launch":
            extra.append("device.exec")
        if moving:
            extra.append("job.move")
        explicit = uncertain
        for action in extra:
            decision = await self._engine.decide(
                call.tenant,
                ActionRequest(
                    call.bot.id, call.run.id, action, scope, device, tainted_by=call.run.tainted_by
                ),
                version=call.bot.version,
            )
            if decision.result == "deny":
                raise ToolError("Device job blocked by policy")
            explicit |= decision.result == "ask"
        check = await self._check(
            call,
            category,
            scope,
            device,
            op,
            {
                "step": step,
                "args": dict(args),
                "previous": str(previous) if moving else None,
                "retry": uncertain,
            },
            summary,
            irreversible=uncertain,
        )
        return Check(replace(check.use, explicit=explicit or check.use.explicit), check.review)

    def admin(self, call: ToolContext, device: UUID) -> Verdict:
        """What the owner's settings say about this bot being administrator on the device."""
        scope = call.task.scope_id or call.bot.scope_id
        action = ActionRequest(call.bot.id, call.run.id, "device.admin", scope, device)
        return evaluate(call.bot, action, self._clock.now()).result

    async def device(
        self,
        call: ToolContext,
        device: UUID,
        op: str,
        args: Mapping[str, JsonValue],
        description: str,
    ) -> Check:
        check = await self._check(
            call,
            _DEVICE[op],
            call.task.scope_id or call.bot.scope_id,
            device,
            op,
            args,
            description,
            irreversible=op == "files.write"
            and (args.get("mode") == "overwrite" or args.get("overwrite") is True),
        )

        if op == "shell.exec" and args.get("admin") is True:
            decision = await self._engine.decide(
                call.tenant,
                ActionRequest(
                    call.bot.id,
                    call.run.id,
                    "device.admin",
                    call.task.scope_id or call.bot.scope_id,
                    device,
                    tainted_by=call.run.tainted_by,
                ),
                version=call.bot.version,
            )
            if decision.result == "deny":
                raise ToolError(ADMIN_OFF)
            if decision.result == "ask":
                await self._not_refused(call, device, ADMIN_ACCESS)
                action = {**check.review.action, "elevate": ADMIN_ACCESS}
                return Check(
                    replace(check.use, explicit=True), replace(check.review, action=action)
                )
        if op == "agent.run" and args.get("expected_tier") in ("cli", "terminal"):
            return replace(check, use=replace(check.use, explicit=True))
        return check

    async def _not_refused(self, call: ToolContext, device: UUID, what: str) -> None:
        """One refusal holds for the rest of the task, as on a phone."""
        for status in ("denied", "expired"):
            for item in await self._access.approvals(call.tenant, status=status, limit=200):
                if (
                    item.task_id == call.task.id
                    and item.review is not None
                    and item.review.elevate == what
                    and item.review.action.get("device") == str(device)
                ):
                    raise ToolError(REFUSED)

    async def request_sdk(self, call: ToolContext, device: UUID, name: str) -> ToolResult:
        """Ask the owner to turn on the experiment SDK there. Their yes turns it on (m32 §4.18)."""
        await self._not_refused(call, device, SDK_ACCESS)
        now, scope = self._clock.now(), call.task.scope_id or call.bot.scope_id
        question = f"May {call.bot.name} use the experiment SDK on {name}?"
        approval = await self._access.request(
            call.tenant,
            ApprovalDraft(
                self._ids(),
                None,
                call.bot.id,
                "tool.execute",
                scope,
                call.task.id,
                call.run.id,
                {"lease_epoch": call.run.lease_epoch},
                Review(
                    {
                        "scope": scope,
                        "device": str(device),
                        "operation": SDK_ACCESS,
                        "elevate": SDK_ACCESS,
                        "bot_version": call.bot.version,
                    },
                    question,
                    now + timedelta(seconds=self._lifetime),
                ),
                call.invocation,
            ),
            now,
        )
        return ToolResult(
            "Waiting for the owner's approval.",
            question=question,
            wait_on="approval",
            approval_id=approval.id,
        )

    async def before(
        self,
        call: ToolContext,
        tool: Tool,
        args: Mapping[str, JsonValue],
        *,
        interactive: bool = True,
    ) -> ToolResult | None:
        # Device tools decide at the point where names have become owner-checked
        # device IDs. User questions have no automated side effect.
        roots: tuple[tuple[str, bool], ...] = ()
        if is_research_tool(tool.name):
            category = research_category(tool.name)
            if category is None or category != tool.action_class or tool.resolves_device:
                raise ToolError("Unsupported research action")
            scope = validate_research(call, tool.name, args)
            if category == "read":
                roots = ((scope, True),)
        else:
            if tool.resolves_device or tool.action_class == "ask":
                return None
            category = _CLASSES.get(tool.action_class)
            if category is None:
                raise ToolError("Unsupported action class")
            scope = call.task.scope_id or call.bot.scope_id
        summary_parts = [tool.name]
        if tool.name == PROPOSE_SHARED:
            project = shared_project(call)
            if project is None:
                raise ToolError("No authorized group project")
            scope = project
            summary_parts.append(scope)
        elif tool.name in ("records.query", "memory.recall"):
            requested = args.get("scope" if tool.name == "memory.recall" else "project")
            personal = f"user:{call.tenant.user_id}"
            if requested is None:
                defaults = call.memory_roots if tool.name == "memory.recall" else None
                selected = (
                    (call.bot.scope_id, *sorted(call.bot.projects))
                    if defaults is None
                    else defaults
                )
                roots = ((personal, False), *((p, True) for p in selected))
                scope = personal if defaults is not None else call.bot.scope_id
                summary_parts.append(f"{len(roots)} selected scopes")
            else:
                scope = str(requested)
                if not call.readable(scope):
                    raise ToolError("The scope is not available")
                roots = ((scope, scope != personal),)
        elif tool.name == "refs.open":
            if self._refs is None:
                raise ToolError("No such reference")
            ref = await self._refs.get(call.tenant, _identifier(args["id"]))
            if ref is None or not call.readable(ref.scope_id):
                raise ToolError("No such reference")
            scope = ref.scope_id
            target_scope = scope
            if ref.kind == "scope":
                target_scope = ref.target_id
            elif ref.kind == "record":
                record = (
                    await self._records.get(call.tenant, _identifier(ref.target_id))
                    if self._records
                    else None
                )
                if record is None:
                    raise ToolError("No such reference")
                target_scope = record.scope_id
            elif ref.kind == "memory":
                item = (
                    await self._memory.get(
                        call.tenant,
                        _identifier(ref.target_id),
                        bot_id=call.bot.id,
                        run_id=call.run.id,
                    )
                    if self._memory
                    else None
                )
                if item is None or item.status != "active":
                    raise ToolError("No such reference")
                target_scope = item.scope_id
            if not call.readable(target_scope):
                raise ToolError("No such reference")
            if target_scope != scope:
                roots = ((scope, False), (target_scope, False))
                summary_parts.extend((scope, target_scope))
        elif tool.name in ("memory.remember", "records.put", "records.get"):
            scope = str(args.get("project") or call.memory_target or call.bot.scope_id)
            if tool.name in ("records.get", "records.put") and args.get("id") is not None:
                if self._records is None:
                    raise ToolError("No such record")
                record = await self._records.get(call.tenant, _identifier(args["id"]))
                if record is None or not call.readable(record.scope_id):
                    raise ToolError("No such record")
                scope = record.scope_id
                if tool.name == "records.put" and args.get("version") is None:
                    raise ToolError(
                        "Read the record and specify its current version before updating it."
                    )
            if not call.readable(scope):
                raise ToolError("The scope is not available")
        if len(roots) <= 1:
            summary_parts.append(scope)
        if tool.name == "tasks.update":
            summary_parts.append(str(call.task.id))
        # Summarize the target, never copy free-form prompts, memory or record bodies
        # into notifications, conversation history, events or the public action ledger.
        named = ("name", "bot") if tool.name in ("bots.create", "bots.update") else ()
        for key in ("id", "version", "type", "kind", *named):
            if args.get(key) is not None:
                summary_parts.append(f"{key}={str(args[key])[:80]}")
        if (
            tool.name == DEVICE_NOTE
            or tool.name in REVIEWED
            or tool.name == WEEKLY_WRITE
            or (tool.name == "tasks.update" and set(args) == {"progress"})
        ):
            # Notes about a device always come from looking at it. They are kept as external
            # text whatever the bot says, so the source is not a reason to ask each time. A
            # suggestion for the archive only waits for the owner, who reads it before it is kept;
            # a question before that would show less. The weekly report is text for the owner and
            # changes nothing in the archive (0027). How far the bot's own task is only tells the
            # owner something. The owner's own rules still apply.
            call = replace(
                call, trust="internal", tainted_by=(), run=replace(call.run, tainted_by=())
            )
        encoded = json.dumps(dict(args), sort_keys=True, ensure_ascii=False)
        summary_parts.append(f"{len(encoded)} chars · {operation_fingerprint(args)[:12]}")
        summary = " · ".join(summary_parts)
        check = await self._check(
            call, category, scope, None, tool.name, args, summary, roots=roots
        )
        if not check.use.explicit:
            return None
        if not interactive:
            raise ToolError("This agent action needs an interactive approval.")
        if await self._access.consume_review(call.tenant, call.bot.id, check.use):
            return None
        invocation = call.invocation
        if invocation is not None and tool.name in ("memory.recall", "memory.remember"):
            invocation = {**invocation, "workspace_memory": _memory_binding(call)}
        approval = await self._access.request(
            call.tenant,
            ApprovalDraft(
                self._ids(),
                None,
                call.bot.id,
                "tool.execute",
                scope,
                call.task.id,
                call.run.id,
                {"fingerprint": check.use.fingerprint, "lease_epoch": call.run.lease_epoch},
                check.review,
                invocation,
            ),
            self._clock.now(),
        )
        return ToolResult(
            "Waiting for the owner's approval.",
            question=summary,
            wait_on="approval",
            approval_id=approval.id,
        )
