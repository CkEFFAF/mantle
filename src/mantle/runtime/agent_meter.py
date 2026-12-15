"""Meter local runs separately. The client cannot choose a run, owner or provider."""

import re
from contextlib import suppress
from dataclasses import replace
from datetime import datetime

from pydantic import JsonValue

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.agents_protocol import (
    Adapter,
    AgentMissing,
    AgentSession,
    AgentStatus,
    AgentStore,
)
from mantle.substrate.tasks_protocol import Run

from .protocol import DeviceBridge, DeviceView, InvokeOutcome, LogSink


def finish_session(
    session: AgentSession, status: AgentStatus, at: datetime, data: JsonValue
) -> AgentSession:
    values = data if isinstance(data, dict) else {}
    fields = values.get("usage")
    usage: JsonObject = {}
    if isinstance(fields, dict):
        for key in ("input_tokens", "output_tokens", "cached_tokens", "cost_micros", "tool_calls"):
            counter = fields.get(key)
            if type(counter) is int and 0 <= counter < 2**53:
                usage[key] = counter
    count = values.get("tool_calls")
    if type(count) is int and 0 <= count < 2**31:
        usage["tool_calls"] = count
    workspace = session.workspace.copy()
    delivery = values.get("delivery")
    if isinstance(delivery, dict):
        for key, pattern in (
            ("branch", r"mantle/[a-f0-9]{32}"),
            ("commit", r"[a-f0-9]{40,64}"),
            ("patch", r"[a-f0-9]{32}\.patch"),
        ):
            item = delivery.get(key)
            if isinstance(item, str) and re.fullmatch(pattern, item):
                workspace[key] = item
        digest = delivery.get("patch_sha256")
        if (
            workspace.get("patch") == session.id.hex + ".patch"
            and isinstance(digest, str)
            and re.fullmatch("[a-f0-9]{64}", digest)
        ):
            workspace["patch_sha256"] = digest
    external = values.get("session_id")
    return replace(
        session,
        status=status,
        finished_at=at,
        workspace=workspace,
        usage=usage or None,
        external_session_id=external
        if isinstance(external, str) and 0 < len(external) <= 1024
        else None,
    )


async def select_adapter(
    store: AgentStore | None, ctx: TenantContext, device: DeviceView, name: str, *, policy: bool
) -> Adapter | None:
    if not store or "agents.v1" not in device.features:
        return None
    for item in await store.installs(ctx, device.id):
        if item.adapter == name and item.available and (item.tier == "acp" or policy):
            return item
    raise AgentMissing


def launch_scope(item: Adapter | None) -> JsonObject:
    if not item or item.tier == "acp":
        return {}
    return {"expected_tier": item.tier, "allowed_actions": ["workspace.read", "reply"]}


def launch_description(item: Adapter | None) -> str:
    if not item or item.tier == "acp":
        return ""
    return f" ({item.tier}, this task only: workspace.read, reply, no network)"


async def invoke_agent(
    store: AgentStore | None,
    adapter: Adapter | None,
    ctx: TenantContext,
    device: DeviceView,
    bridge: DeviceBridge,
    args: JsonObject,
    run: Run,
    clock: Clock,
    ids: IdSource,
    *,
    timeout_s: float,
    on_log: LogSink | None = None,
    fence: bool = True,
) -> InvokeOutcome:
    started: AgentSession | None = None
    if store and adapter:
        item = AgentSession(
            ids(),
            adapter.id,
            run.id,
            run.lease_epoch,
            {"repository": args["cwd"], "tier": adapter.tier, **launch_scope(adapter)},
            clock.now(),
        )
        await store.start(ctx, item)
        started = item
        args = {**args, "session_key": item.id.hex, "expected_tier": adapter.tier}
    try:
        result = await bridge.invoke(
            ctx,
            device.id,
            "agent.run",
            args,
            run_id=run.id,
            timeout_s=timeout_s,
            on_log=on_log,
            lease_epoch=run.lease_epoch if adapter or fence else None,
        )
    except BaseException:
        if store and started:
            with suppress(AgentMissing):
                await store.finish(ctx, finish_session(started, "cancelled", clock.now(), None))
        raise
    if store and started:
        await store.finish(
            ctx,
            finish_session(started, "done" if result.ok else "failed", clock.now(), result.data),
        )
    return result
