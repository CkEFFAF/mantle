from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True, slots=True)
class ModelMessage:
    role: Literal["system", "user", "assistant", "developer"]
    content: str


@dataclass(frozen=True, slots=True)
class ModelRequest:
    model: str
    messages: tuple[ModelMessage, ...]
    response_format: Literal["text", "json_object"] = "text"


@dataclass(frozen=True, slots=True)
class ModelResponse:
    content: str
    input_tokens: int
    output_tokens: int


class ModelGateway(Protocol):
    async def complete(self, request: ModelRequest) -> ModelResponse: ...
