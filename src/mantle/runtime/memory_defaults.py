"""Resolve workspace memory defaults without extending a bot's knowledge boundary."""

from collections.abc import Mapping
from dataclasses import replace

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_protocol import Bot, bot_scope
from mantle.substrate.workspaces_protocol import WorkspaceStore

from .tools import ToolContext, ToolError


def read_roots(ctx: TenantContext, bot: Bot, settings: JsonObject) -> tuple[str, ...] | None:
    """Intersect subtrees. The personal root is an exact, separately bound match."""
    if "memory.read_scopes" not in settings:
        return None
    paths = settings["memory.read_scopes"]
    if not isinstance(paths, list) or bot.scope_id != bot_scope(ctx.user_id, bot.slug):
        return ()
    personal = f"user:{ctx.user_id}"
    permitted = {personal, *(f"group:{group}" for group in ctx.group_ids)}
    roots: set[str] = set()
    for path in paths:
        if not isinstance(path, str) or path == personal or path.partition("/")[0] not in permitted:
            continue
        for allowed in (bot.scope_id, *bot.projects):
            if allowed == personal:
                continue
            if path == allowed or path.startswith(allowed + "/"):
                roots.add(path)
            elif allowed.startswith(path + "/"):
                roots.add(allowed)
    return tuple(sorted(r for r in roots if not any(r.startswith(p + "/") for p in roots)))


async def bind_memory(
    store: WorkspaceStore | None, call: ToolContext, args: Mapping[str, JsonValue], *, write: bool
) -> ToolContext:
    """Select once before the policy engine sees this call, including on approval replay."""
    if store is None or (args.get("project") if write else args.get("scope")):
        return call
    ctx, bot = call.tenant, call.bot
    if bot.scope_id != bot_scope(ctx.user_id, bot.slug):
        raise ToolError("The bot is unavailable")
    settings = await store.settings_for_bot(ctx, bot.id, call.task.scope_id, work=call.work)
    if not write:
        return replace(call, memory_roots=read_roots(ctx, bot, settings))
    target = settings.get("memory.write_scope", bot.scope_id)
    if (
        not isinstance(target, str)
        or not target.startswith(f"user:{ctx.user_id}/")
        or not call.writable(target)
        or (target != bot.scope_id and "memory.remember" not in bot.tools)
    ):
        # Never send private content to a shared space by default. Legacy ACP
        # read grants can save only a private observation in their own bot.
        raise ToolError("The default memory scope is not writable by this bot")
    return replace(call, memory_target=target)


async def verify_memory(
    store: WorkspaceStore | None, call: ToolContext, args: Mapping[str, JsonValue], *, write: bool
) -> None:
    live = await bind_memory(store, call, args, write=write)
    if live.memory_roots != call.memory_roots or live.memory_target != call.memory_target:
        raise ToolError("Workspace memory settings changed")
