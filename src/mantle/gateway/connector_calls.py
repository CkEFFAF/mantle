"""Server-side MCP call boundary shared by dispatchers. No public tool-call route."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from uuid import UUID

from pydantic import SecretStr

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.fabric.bot_connectors import BotConnectorService, ToolBinding
from mantle.fabric.connector_discovery import ConnectorDiscoveryTransport, call_connector_tool
from mantle.runtime.connector_permissions import (
    ConnectorApproval,
    ConnectorPermissions,
    ConnectorSafety,
    connector_arguments_digest,
)
from mantle.runtime.permissions import Amount, PermissionEngine
from mantle.runtime.tools import ToolContext, ToolError, ToolResult
from mantle.substrate.connectors_protocol import ConnectorStore
from mantle.substrate.device_access_protocol import DeviceAccessStore
from mantle.substrate.tasks_protocol import Run, Task, TaskStore


@dataclass(frozen=True, slots=True)
class ConnectorBudget:
    """Only the server can supply current costs and the quota decision."""

    within_quota: bool
    amount: Amount | None = None
    irreversible: bool = False


type BudgetCheck = Callable[[Task, Run, ToolBinding], Awaitable[ConnectorBudget]]


class ConnectorCalls:
    """Require a current grant, task, lease, quota and single-use permission before dispatch.

    There is deliberately no automatic retry: after an uncertain response only
    the owner can establish the remote effect. A caller must prevent run replay
    and protect pending inputs separately, including across approval waits.
    """

    def __init__(
        self,
        bindings: BotConnectorService,
        connectors: ConnectorStore,
        tasks: TaskStore,
        transport: ConnectorDiscoveryTransport,
        engine: PermissionEngine,
        approvals: DeviceAccessStore,
        clock: Clock,
        ids: IdSource,
        budget: BudgetCheck,
    ) -> None:
        self._bindings = bindings
        self._connectors = connectors
        self._tasks = tasks
        self._transport = transport
        self._budget = budget
        self._permissions = ConnectorPermissions[ToolBinding](
            engine, approvals, clock, ids, self._recheck
        )

    async def _recheck(self, call: ToolContext, binding: ToolBinding) -> ConnectorSafety:
        task = await self._tasks.get(call.tenant, call.task.id)
        run = await self._tasks.get_run(call.tenant, call.run.id)
        if task is None or run is None or task.id != call.task.id or run.id != call.run.id:
            raise LookupError
        if task.bot_id != binding.bot_id or run.bot_id != binding.bot_id or run.task_id != task.id:
            raise LookupError
        if (
            task.version != call.task.version
            or task.untrusted_handoff != call.task.untrusted_handoff
        ):
            raise LookupError
        budget = await self._budget(task, run, binding)
        if call.check_run is not None:
            await call.check_run()
        await self._bindings.recheck(call.tenant, binding)
        return ConnectorSafety(
            task,
            run,
            budget.within_quota,
            budget.amount,
            budget.irreversible or binding.action_class == "delete",
        )

    async def invoke(
        self,
        call: ToolContext,
        connector_id: UUID,
        tool_name: str,
        arguments: JsonObject,
        *,
        approval_id: UUID | None = None,
    ) -> ToolResult:
        # Snapshot before the first await. Never pass a caller-controlled mutable
        # dictionary through authorization and serialize it again after approval.
        try:
            encoded = json.dumps(arguments, sort_keys=True, allow_nan=False, separators=(",", ":"))
            if len(encoded) > 64 * 1024 or not isinstance(arguments, dict):
                raise ValueError
            frozen: JsonObject = json.loads(encoded)
            digest = connector_arguments_digest(frozen)
        except (TypeError, ValueError, RecursionError):
            raise ToolError("Invalid external tool arguments") from None
        if call.work is not None:
            raise ToolError("An external tool cannot run inside a transaction")
        if call.task.untrusted_handoff and call.trust != "untrusted":
            raise ToolError("Untrusted external task requires isolated handling")
        try:
            scope = call.task.scope_id or call.bot.scope_id
            binding = await self._bindings.resolve(
                call.tenant, call.bot.id, scope, connector_id, tool_name
            )
            permission = await self._permissions.authorize(
                call, binding, digest, approval_id=approval_id
            )
            if isinstance(permission, ConnectorApproval):
                return ToolResult(
                    "",
                    question=permission.summary,
                    wait_on="approval",
                    approval_id=permission.approval_id,
                )
            # Never read a credential until the policy and approval checks pass.
            row = await self._connectors.get(call.tenant, connector_id)
            if (
                row is None
                or row.id != connector_id
                or row.owner.kind != "user"
                or row.owner.id != call.tenant.user_id
                or row.version != binding.connector_version
            ):
                raise LookupError
            token = await self._connectors.credential(
                call.tenant, row.id, if_version=binding.connector_version
            )
            if (token is None) != (row.auth_kind == "none"):
                raise LookupError
            await self._bindings.recheck(call.tenant, binding)

            async def before_call() -> None:
                await permission.before_dispatch(connector_arguments_digest(frozen))

            reply = await call_connector_tool(
                self._transport,
                SecretStr(row.url),
                approved_tool=binding.tool,
                arguments=frozen,
                bearer=token,
                before_call=before_call,
            )
        except Exception:  # noqa: BLE001 - remote and store errors may contain private data.
            pass
        else:
            return ToolResult(
                reply.text, trust=reply.trust, references=(f"connector:{connector_id}",)
            )
        raise ToolError("External tool unavailable or outcome unknown. Do not retry automatically.")
