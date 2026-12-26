"""In-process device simulator. A scripted ACP turn only sees its bound MCP callback."""

import json
from collections.abc import Awaitable, Callable
from uuid import UUID

from mantle_protocol import ResultPayload

from mantle.core.protocol import JsonObject

type Script = Callable[[UUID, int], Awaitable[JsonObject]]


class DutyAgent:
    def __init__(self, script: Script) -> None:
        self.features = frozenset({"invoke.v1", "duty.v1", "call.v1", "acp"})
        self.script = script
        self.runs: list[UUID] = []
        self.args: list[JsonObject] = []

    def online(self, _owner: UUID, _device: UUID) -> frozenset[str]:
        return self.features

    async def invoke(
        self,
        owner: UUID,
        device: UUID,
        op: str,
        args: JsonObject,
        *,
        run_id: UUID,
        lease_epoch: int,
        timeout_s: float,
        before_send: Callable[[], Awaitable[None]],
    ) -> ResultPayload:
        assert op == "agent.run" and args["duty"] is True
        assert timeout_s > 0 and args["expected_tier"] == "acp"
        assert "session_id" not in args and "allowed_root" in args
        await before_send()
        self.runs.append(run_id)
        self.args.append(args)
        reply = await self.script(run_id, lease_epoch)
        return ResultPayload(ok=True, data={"text": json.dumps(reply), "stop_reason": "end_turn"})
