"""Fail closed on group, run, assignment and input trust before offering a proposal."""

from typing import TYPE_CHECKING
from uuid import UUID

from mantle.core.grants import grant_scope
from mantle.substrate.bots_protocol import bot_scope

if TYPE_CHECKING:
    from .tools import ToolContext


PROPOSE_SHARED = "memory.propose_shared"


def shared_project(call: "ToolContext") -> str | None:
    """Do not accept a group id, user id or a source memory id from the model."""
    task, run, bot = call.task, call.run, call.bot
    scope = task.scope_id
    if scope is None:
        # Tasks and their scope FK remain owner-local. Only interactive creation
        # may pin an independent shared project in immutable creator metadata.
        project = task.created_by.get("shared_project_id")
        if (
            not isinstance(project, str)
            or project.count("/") != 1
            or task.created_by
            != {"kind": "user", "id": str(call.tenant.user_id), "shared_project_id": project}
            or task.conversation_id is not None
            or task.parent_id is not None
            or task.trigger_id is not None
            or task.workflow_run_id is not None
        ):
            return None
        scope = project
    parts = scope.split("/")
    if (
        bot.status != "active"
        or task.has_device_job
        or run.device_id is not None
        or bot.runtime.get("kind") != "native"
        or task.bot_id != bot.id
        or task.status != "running"
        or run.bot_id != bot.id
        or run.task_id != task.id
        or run.status != "running"
        or run.ended_at is not None
        or call.tainted_by
        or run.tainted_by
        or call.trust == "untrusted"
        or bot.scope_id != bot_scope(call.tenant.user_id, bot.slug)
        or task.untrusted_handoff
        or len(parts) < 2
        or not parts[0].startswith("group:")
        or not parts[1].startswith("project:")
        or any(not part.startswith(("task:", "session:")) for part in parts[2:])
        or "/".join(parts[:2]) not in bot.projects
    ):
        return None
    try:
        group = UUID(parts[0][6:])
        if parts[0] != f"group:{group}" or grant_scope(scope) != scope:
            raise ValueError
    except ValueError:
        return None
    return "/".join(parts[:2])


def proposal_target(call: "ToolContext") -> UUID | None:
    project = shared_project(call)
    if project is None or PROPOSE_SHARED not in call.bot.tools:
        return None
    group = UUID(project.partition("/")[0][6:])
    if call.tenant.group_ids and group not in call.tenant.group_write_ids:
        return None
    return group
