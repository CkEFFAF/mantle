"""One fresh ACP turn per duty attempt. Only an authorized preflight can signal fallback."""

import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from uuid import UUID

from fastapi import FastAPI
from mantle_protocol import CallResultPayload
from pydantic import ValidationError

from mantle.core.executor import agent_choice, may_launch
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.fabric.links import DeviceLinks, DeviceUnavailable
from mantle.learning.duties import DUTIES, validate_output
from mantle.learning.visual_checker import CheckerUnavailable, InvalidVisual, check_frames
from mantle.learning.visuals import HINTS, check_visual
from mantle.review.opinions import check as check_opinions
from mantle.runtime.duties import FallbackReason, UnavailableBeforeDispatch
from mantle.runtime.duty_tools import SUBMIT_PLAN, SUBMIT_SECTION, DutyTools
from mantle.runtime.paper_tools import paper_reading
from mantle.runtime.permissions import ActionRequest, PermissionEngine, evaluate
from mantle.runtime.protocol import DeviceOffline
from mantle.runtime.tools import ToolError
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_protocol import Bot
from mantle.substrate.database import Database
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.device_access_protocol import normal_path
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.duties_protocol import OPINION, DutyTask
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.learning_protocol import InvalidLearning
from mantle.substrate.papers import PostgresPaperStore
from mantle.substrate.workspaces import PostgresWorkspaceStore
from mantle.substrate.workspaces_protocol import bot_workspace_domains

from .agent_quotas import plan_used_up
from .learning_duties import LearningDuties
from .routes.agents import Discovery

WEB_FEATURE = "duty.web.v1"
WEB_RUN_S = 1150.0
_FENCED = re.compile(r"\s*```(?:json)?\s*\n(.*)\n\s*```\s*", re.S)


@dataclass(frozen=True, slots=True)
class _Turn:
    owner: UUID
    device: UUID
    epoch: int
    tools: DutyTools
    verify: Callable[[], Awaitable[None]]


def _active(app: FastAPI) -> dict[UUID, _Turn]:
    if not hasattr(app.state, "duty_turns"):
        app.state.duty_turns = {}
    turns: dict[UUID, _Turn] = app.state.duty_turns
    return turns


_MINOR = frozenset({"needs_generation", "unknown_field", "myths", "ask_explain", "emoji"})
"""Not worth another round."""


async def dispatch_duty_call(
    app: FastAPI, owner: UUID, device: UUID, run_id: UUID, epoch: int, tool: str, args: JsonObject
) -> CallResultPayload | None:
    """DeviceLinks derives the binding from the in-flight invoke, never from model arguments."""
    turns = _active(app)
    turn = turns.get(run_id)
    if turn is None:
        return None
    denied = CallResultPayload(ok=False, error="Duty tool unavailable")
    if (owner, device, epoch) != (turn.owner, turn.device, turn.epoch):
        return denied
    try:
        await turn.verify()
        if turns.get(run_id) is not turn:
            return denied
        content = await turn.tools.call(tool, args)
        return CallResultPayload(ok=True, content=content)
    except InvalidVisual as error:
        # Only bounded checker codes and static hints. Never forward draft data.
        return CallResultPayload(
            ok=False,
            error=json.dumps(
                {
                    "issues": [asdict(issue) for issue in error.issues[:12]],
                    # Its own ids, so a wrong reference is put right in one go.
                    "ids": list(error.ids),
                },
                ensure_ascii=False,
            ),
        )
    except CheckerUnavailable:
        return CallResultPayload(ok=False, error="Visual checker unavailable")
    except InvalidLearning as error:
        # Only the place, never the text: the agent knows what it wrote there.
        where = str(error)[:80]
        hint = HINTS.get(where, "") if tool == "mantle.learning.visual.write" else ""
        return CallResultPayload(ok=False, error=f"没有收下，请改好再交：{where}。{hint}")
    except (PermissionError, ValueError, LookupError, ToolError, OverflowError, RecursionError):
        return denied


async def missing_agent(
    links: DeviceLinks, ctx: TenantContext, device: UUID, name: str, request_id: UUID
) -> bool:
    """Use a fresh, command-free catalog. Stale, missing or untrusted results cannot opt in."""
    try:
        result = await links.invoke(
            ctx.user_id, device, "agent.catalog", {}, run_id=request_id, timeout_s=15
        )
        if not result.ok:
            if result.error and result.error.code.value == "forbidden":
                raise PermissionError
            raise DeviceOffline
        items = Discovery.model_validate(result.data).items
    except (DeviceUnavailable, TimeoutError, ValidationError):
        raise DeviceOffline from None
    if len({item.adapter for item in items}) != len(items):
        raise DeviceOffline
    matching = next((item for item in items if item.adapter == name), None)
    if matching is None:
        # Catalogs can be truncated at 128 entries.
        if len(items) == 128:
            raise DeviceOffline
        return True
    if matching.auth_status == "needs_login" or matching.tier != "acp":
        raise PermissionError
    return not matching.available


async def run_acp(
    app: FastAPI,
    database: Database,
    clock: Clock,
    ctx: TenantContext,
    bot: Bot,
    task: DutyTask,
    prompt: str,
) -> JsonObject:
    """Run only on the configured, authorized device. The caller validates and saves the result."""
    runtime = bot.runtime
    if (
        runtime.get("kind") != "acp"
        or task.bot_id != bot.id
        or task.lease_id is None
        or task.lease_until is None
    ):
        raise PermissionError
    lease = task.lease_id
    agent, path = runtime.get("agent"), runtime.get("cwd")
    if (
        not isinstance(agent, str)
        or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", agent)
        or not isinstance(path, str)
        or not path
    ):
        raise PermissionError
    device = UUID(str(runtime.get("device_id")))
    cwd = normal_path(path)
    if not may_launch(runtime, device, bot.home_device, bot.allowed_devices):
        raise PermissionError
    spec = DUTIES.get(task.duty)
    must_search = spec is not None and spec.web
    # Nobody else can search the web for this one, so it waits for its device.
    fallback = runtime.get("fallback") == "native" and task.executor is None and not must_search
    links: DeviceLinks | None = getattr(app.state, "device_links", None)
    if links is None:
        raise DeviceOffline
    features = links.online(ctx.user_id, device)
    if features is None:
        if not fallback:
            raise DeviceOffline
    elif not {"acp", "invoke.v1", "call.v1", "duty.v1"}.issubset(features):
        raise DeviceOffline
    elif must_search and WEB_FEATURE not in features:
        # An older client would run it in the agent's folder, with its files in reach.
        raise DeviceOffline
    # Writing searches when its device can, and goes on with the given materials when it cannot.
    web = must_search or (
        spec is not None
        and bool(spec.searches)
        and task.input.get("web") is True
        and features is not None
        and WEB_FEATURE in features
    )
    ids: IdSource = app.state.device_ids
    run_id = ids()
    duties = PostgresDutyStore(database)
    access = PostgresDeviceAccessStore(database, clock)
    events = PostgresEventLog(database, clock)
    bots = PostgresBotStore(database, events)
    # The adapter and directory come exclusively from the owner's bot configuration.
    # The untrusted prompt cannot add arguments, resume a session or invoke other tools.
    action = ActionRequest(bot.id, run_id, "agent.elevate", task.scope_id or bot.scope_id, device)
    # The owner names the bots of a council one by one and starts it, which answers the question a
    # bot would otherwise have to ask (0018 §4). A refusal still holds.
    chosen = task.duty == OPINION
    # A learning plan is likewise started by hand for one named bot (0020 §3).
    allowed = ("allow", "ask") if chosen or must_search else ("allow",)
    decision = await PermissionEngine(bots, events, clock).decide(ctx, action, version=bot.version)
    if decision.result not in allowed:
        raise PermissionError
    root = await access.use(ctx, device, "agent", cwd, bot.id, consume=False)
    if root is None:
        raise PermissionError

    async def verify() -> None:
        current = await bots.get(ctx, bot.id)
        if (
            current is None
            or current.version != bot.version
            or current.runtime != runtime
            or not may_launch(current.runtime, device, current.home_device, current.allowed_devices)
            or evaluate(current, action, clock.now()).result not in allowed
            or not chosen
            and (await duties.assignments(ctx)).get(task.duty) != bot.id
            or (
                task.duty == "learning.rewrite"
                and "block" in task.input
                and "learning"
                not in await bot_workspace_domains(PostgresWorkspaceStore(database), ctx, current)
            )
            or await access.use(ctx, device, "agent", cwd, bot.id, consume=False) != root
        ):
            raise PermissionError
        live = await duties.check_lease(ctx, task.id, lease, clock.now())
        if (
            live.bot_id != bot.id
            or live.duty != task.duty
            or live.scope_id != task.scope_id
            or live.subject != task.subject
            or live.input != task.input
            or live.attempt != task.attempt
        ):
            raise PermissionError

    async def launch() -> None:
        await verify()
        await duties.record_execution(ctx, task.id, lease, "local_agent", clock.now())
        if await access.use(ctx, device, "agent", cwd, bot.id) != root:
            raise PermissionError

    def validate(draft: JsonObject) -> None:
        if chosen:
            return check_opinions(task.input, draft)
        if draft.get("found") and not web:
            raise InvalidLearning("found")
        validate_output(task.duty, task.subject, task.input, draft)

    if spec is None and not chosen:
        raise PermissionError
    if fallback:
        await verify()
        reason: FallbackReason | None = None
        if features is None:
            reason = "device_offline"
        elif "agents.v1" in features and await missing_agent(links, ctx, device, agent, ids()):
            reason = "agent_missing"
        elif await plan_used_up(app.state, links, ctx.user_id, device, agent, cwd):
            reason = "quota_exhausted"
        if reason is not None:
            enrolled = await PostgresDeviceRegistry(database, events).get(ctx, device)
            if (
                enrolled is None
                or enrolled.owner_id != ctx.user_id
                or enrolled.revoked_at is not None
                or enrolled.cert_expires_at <= clock.now()
            ):
                raise PermissionError
            await verify()
            if links.online(ctx.user_id, device) != features or (
                reason == "device_offline" and enrolled.status != "offline"
            ):
                raise DeviceOffline
            raise UnavailableBeforeDispatch(reason)

    async def inspect_visual(draft: JsonObject) -> list[JsonObject]:
        spec_data, about = draft.get("spec"), draft.get("explanation")
        if (
            task.duty != "learning.visual"
            or not isinstance(spec_data, dict)
            or not isinstance(about, dict)
        ):
            raise PermissionError
        # This is the submit boundary. Device previews never call this checker.
        issues = await check_frames(*check_visual(spec_data, about))
        await verify()
        if _active(app).get(run_id) is not turn:
            raise PermissionError
        return [asdict(issue) for issue in issues if issue.code not in _MINOR]

    async def accept(draft: JsonObject) -> None:
        learning = LearningDuties(database, clock, ids)
        check = learning.resolve_plan if must_search else learning.resolve_section
        await check(ctx, task.input, draft)
        await verify()

    offered = spec.tools if spec else ()
    if web and spec and spec.searches:
        prompt = f"{spec.searches}\n{prompt}"
        # The usual tool has no place for new sources.
        offered = tuple(name for name in offered if name != "learning.section.write")
    tools = DutyTools(
        ctx,
        bot,
        task.input,
        offered,
        validate,
        inspect_visual=inspect_visual,
        library=paper_reading(PostgresPaperStore(database, events)) if web else (),
        submit=(SUBMIT_PLAN if must_search else SUBMIT_SECTION, accept) if web else None,
    )
    timeout = min(
        3600.0 if not web else WEB_RUN_S, (task.lease_until - clock.now()).total_seconds()
    )
    if timeout <= 0:
        raise PermissionError
    turns = _active(app)
    if run_id in turns:
        raise PermissionError
    epoch = task.attempt
    turn = _Turn(ctx.user_id, device, epoch, tools, verify)
    turns[run_id] = turn
    try:
        result = await links.invoke(
            ctx.user_id,
            device,
            "agent.run",
            {
                "duty": True,
                "expected_tier": "acp",
                "cwd": cwd,
                "agent": agent,
                "allowed_root": root,
                "prompt": prompt,
                "timeout_s": timeout,
                **({"web": True} if web else {}),
                **agent_choice(bot.runtime),
            },
            run_id=run_id,
            lease_epoch=epoch,
            timeout_s=timeout,
            before_send=launch,
        )
    except DeviceUnavailable:
        raise DeviceOffline from None
    finally:
        del turns[run_id]
    await verify()
    if not result.ok:
        if result.error and result.error.code.value in {
            "not_found",
            "state_conflict",
            "device_unavailable",
            "service_unavailable",
        }:
            raise DeviceOffline
        if result.error and result.error.code.value == "forbidden":
            raise PermissionError
        raise ValueError("Agent invocation failed")
    if not isinstance(result.data, dict) or result.data.get("stop_reason") != "end_turn":
        raise ValueError("Incomplete duty response")
    if tools.draft is not None:
        return tools.draft
    if tools.visual_submitted:
        # A rejected submission cannot fall back to an unchecked final message.
        raise ValueError("No accepted visual draft")
    raw = result.data.get("text")
    if not isinstance(raw, str) or len(raw) > 131072:
        raise ValueError("Invalid duty response")
    if fenced := _FENCED.fullmatch(raw):
        raw = fenced[1]
    try:
        output = json.loads(raw)
    except (RecursionError, ValueError):
        raise ValueError("Invalid duty response") from None
    if not isinstance(output, dict) or (output.get("found") and not web):
        raise ValueError("Invalid duty response")
    return output
