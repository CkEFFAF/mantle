"""Model requests and responses shared by every provider adapter."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

from pydantic import JsonValue

type Role = Literal["system", "user", "assistant", "developer", "tool"]
type ChatApi = Literal["chat-completions", "messages", "responses"]
CHAT_APIS: tuple[ChatApi, ...] = ("chat-completions", "messages", "responses")


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    arguments: str
    """The JSON arguments exactly as the model produced them."""


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, JsonValue]


@dataclass(frozen=True, slots=True)
class ModelMessage:
    role: Role
    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    reasoning: str = ""
    """What the model thought before this answer, for the providers that want it back."""
    reasoning_model: str = ""
    """The model that thought it. No other model gets it."""


@dataclass(frozen=True, slots=True)
class ModelRequest:
    model: str
    messages: tuple[ModelMessage, ...]
    response_format: Literal["text", "json_object"] = "text"
    tools: tuple[ToolSpec, ...] = ()
    max_output_tokens: int | None = None
    temperature: float | None = None
    session_id: str | None = None
    hosted_fallback: bool = False
    api: ChatApi | None = None
    """Which of a provider's interfaces this model speaks; unset means its usual one."""


def returned_thinking(
    adapter: str, model: str, request: ModelRequest, message: ModelMessage
) -> str:
    """What goes back to the model of its own thinking. DeepSeek asks for it in a request with
    tools: without it the model starts over at every step and takes about twice as many. Other
    models may refuse the field."""
    wanted = (
        adapter in ("deepseek", "opencode_go")
        and model.startswith("deepseek")
        and request.api in (None, "chat-completions")
        and bool(request.tools)
        and message.reasoning_model == model
    )
    return message.reasoning if wanted else ""


@dataclass(frozen=True, slots=True)
class ModelResponse:
    content: str
    input_tokens: int
    output_tokens: int
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    reasoning: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    finish_reason: str = "stop"
    model: str | None = None
    request_id: str | None = None


@dataclass(frozen=True, slots=True)
class StreamDelta:
    """One streamed piece: text, reasoning text, or the final assembled response."""

    kind: Literal["token", "reasoning", "done"]
    text: str = ""
    response: ModelResponse | None = None


@dataclass(frozen=True, slots=True)
class RateLimits:
    """What a provider's response headers said about remaining capacity."""

    remaining_requests: int | None = None
    remaining_tokens: int | None = None
    retry_after_s: float | None = None


@dataclass(frozen=True, slots=True)
class QuotaObservation:
    kind: Literal["rolling_5h", "daily", "weekly", "monthly", "balance"]
    used: float | None
    limit: float | None
    unit: Literal["usd", "cny", "tokens", "requests", "percent"]
    status: Literal["ok", "near", "limited"]
    resets_at: datetime | None = None
    details: dict[str, JsonValue] = field(default_factory=dict)


class ProviderError(RuntimeError):
    """A provider call failed; ``retryable`` says whether another binding may help."""

    retryable = True


class ProviderAuthError(ProviderError):
    retryable = True


class ProviderRequestError(ProviderError):
    retryable = False


class ProviderRateLimited(ProviderError):
    def __init__(self, retry_after_s: float | None = None) -> None:
        super().__init__("Provider rate limit reached")
        self.retry_after_s = retry_after_s


class ProviderUnavailable(ProviderError):
    pass


class ModelGateway(Protocol):
    async def complete(self, request: ModelRequest) -> ModelResponse: ...


class ProviderAdapter(Protocol):
    """One provider account's API. Implementations never log credentials or bodies."""

    async def complete(self, request: ModelRequest) -> ModelResponse: ...

    def stream(self, request: ModelRequest) -> AsyncIterator[StreamDelta]: ...

    async def list_models(self) -> list[str]: ...

    async def quotas(self) -> list[QuotaObservation]: ...
