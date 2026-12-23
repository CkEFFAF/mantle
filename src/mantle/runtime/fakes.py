from collections.abc import AsyncIterator, Sequence

from mantle.core.tenancy import TenantContext

from .model import ModelCall, ModelPiece, ModelReply, ModelUnavailable
from .protocol import RuntimePort


class FakeRuntime(RuntimePort):
    """In-memory implementation of the runtime boundary."""


class ScriptedModel:
    """Answers each call with the next scripted reply; ``None`` means no model answered.

    An exception is raised as it is.
    """

    def __init__(self, replies: Sequence[ModelReply | None | Exception]) -> None:
        self._replies = list(replies)
        self.calls: list[ModelCall] = []

    async def stream(self, ctx: TenantContext, call: ModelCall) -> AsyncIterator[ModelPiece]:
        self.calls.append(call)
        if not self._replies:
            raise AssertionError("The script has no reply for this call")
        reply = self._replies.pop(0)
        if reply is None:
            raise ModelUnavailable
        if isinstance(reply, Exception):
            raise reply
        for word in reply.content.split(" ") if reply.content else []:
            yield ModelPiece("token", word + " ")
        yield ModelPiece("done", reply=reply)
