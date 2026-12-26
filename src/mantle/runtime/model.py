"""What the runtime needs from a model gateway, without importing the models package.

The gateway's composition root adapts ``mantle.models.gateway.ModelRouter`` to this.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Literal, Protocol
from uuid import UUID

from pydantic import JsonValue

from mantle.core.tenancy import TenantContext
from mantle.core.trust import RefId, TrustLevel
from mantle.substrate.context_protocol import RecallSelection

type Role = Literal["system", "user", "assistant", "tool"]


@dataclass(frozen=True, slots=True)
class CallRef:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True, slots=True)
class Message:
    role: Role
    content: str
    tool_calls: tuple[CallRef, ...] = ()
    tool_call_id: str | None = None
    trust: TrustLevel = "trusted"
    references: tuple[RefId, ...] = ()
    recall: RecallSelection | None = None
    external_sources: tuple[RefId, ...] = ()
    reasoning: str = field(default="", repr=False)
    """The thinking behind a step of this run, handed back so the model goes on from it instead
    of starting over. It lives in the run's memory only and is never saved or shown again."""
    reasoning_model: str = ""


@dataclass(frozen=True, slots=True)
class ToolDef:
    name: str
    description: str
    parameters: dict[str, JsonValue]


@dataclass(frozen=True, slots=True)
class ModelCall:
    profile: str
    messages: tuple[Message, ...]
    tools: tuple[ToolDef, ...] = ()
    bot_profiles: dict[str, JsonValue] = field(default_factory=dict)
    bot_id: UUID | None = None
    scope_id: str | None = None
    task_id: UUID | None = None
    run_id: UUID | None = None
    max_output_tokens: int | None = None
    conversation_id: UUID | None = None
    background: bool = False
    response_format: Literal["text", "json_object"] | None = None
    minimum_context_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class ModelReply:
    content: str
    tool_calls: tuple[CallRef, ...]
    model: str
    reasoning: str = ""
    trust: TrustLevel = "internal"
    cut_short: bool = False
    """The model ran out of output room, thinking included, before it was finished."""


@dataclass(frozen=True, slots=True)
class ModelPiece:
    kind: Literal["token", "reasoning", "done"]
    text: str = ""
    reply: ModelReply | None = None


class ModelUnavailable(RuntimeError):
    """No binding could answer; ``transient`` says the same call may work a little later."""

    def __init__(self, *args: object, transient: bool = False) -> None:
        super().__init__(*args)
        self.transient = transient


class LocalModelUnavailable(ModelUnavailable):
    """A background call is waiting for a local model to come online."""


class UsageLimitHit(RuntimeError):
    """A usage limit stops the call until it resets or the user raises it."""


class ModelCaller(Protocol):
    def stream(self, ctx: TenantContext, call: ModelCall) -> AsyncIterator[ModelPiece]: ...
