"""Wire types for a plain text or JSON completion on an owner's enrolled device."""

from base64 import b32encode
from hashlib import sha256
from ipaddress import ip_address
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

MODEL_COMPLETE = "model.complete"
MODEL_TIMEOUT_S = 40
MODEL_ID_PREFIX = "model.id."
_CONTEXT_BYTES = 512 * 1024
_MAX_OUTPUT = 4096


def _local_model_name(name: str) -> str:
    if name.casefold().endswith((":cloud", "-cloud")):
        raise ValueError("Hosted Ollama models cannot be registered as local models")
    return name


type ModelName = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}$"),
    AfterValidator(_local_model_name),
]


def model_id_feature(model: str) -> str:
    """Advertise a model identity without putting the model name in the device handshake."""
    digest = b32encode(sha256(model.encode()).digest()).decode("ascii").lower().rstrip("=")
    return MODEL_ID_PREFIX + digest


def loopback_base_url(value: str) -> str:
    """Accept a numeric HTTP loopback address, without DNS, credentials or extra paths."""
    try:
        url = urlsplit(value)
        host = ip_address(url.hostname or "")
        port = url.port
    except ValueError:
        raise ValueError("A numeric loopback model address is required") from None
    if (
        url.scheme != "http"
        or not host.is_loopback
        or port is None
        or port == 0
        or url.username is not None
        or url.password is not None
        or url.path.rstrip("/") not in ("", "/v1")
        or url.query
        or url.fragment
    ):
        raise ValueError("A numeric loopback model address is required")
    authority = f"[{host}]:{port}" if host.version == 6 else f"{host}:{port}"
    return f"http://{authority}/v1"


class LocalMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    role: Literal["system", "user", "assistant"]
    content: str


class LocalCompletionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    messages: Annotated[list[LocalMessage], Field(min_length=1, max_length=64)]
    max_output_tokens: int = Field(default=1600, ge=1, le=_MAX_OUTPUT)
    response_format: Literal["text", "json_object"] = "text"
    model_id: str | None = Field(default=None, pattern=r"^model\.id\.[a-z2-7]{52}$")

    @model_validator(mode="after")
    def bounded_context(self) -> "LocalCompletionRequest":
        if sum(len(message.content.encode()) for message in self.messages) > _CONTEXT_BYTES:
            raise ValueError("The local model context is too large")
        return self

    def provider_body(self, model: str) -> dict[str, Any]:
        body = {
            "model": model,
            "messages": [message.model_dump() for message in self.messages],
            "max_tokens": self.max_output_tokens,
            "stream": False,
        }
        if self.response_format == "json_object":
            body["response_format"] = {"type": "json_object"}
        return body


class LocalCompletionResult(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    model: ModelName
    content: Annotated[str, StringConstraints(min_length=1, max_length=64_000)]
    input_tokens: int = Field(default=0, ge=0, le=10_000_000)
    output_tokens: int = Field(default=0, ge=0, le=10_000_000)

    @classmethod
    def from_provider(cls, data: object, model: str) -> "LocalCompletionResult":
        try:
            reply = _ProviderCompletion.model_validate(data)
            return cls(
                model=model,
                content=reply.choices[0].message.content,
                input_tokens=reply.usage.prompt_tokens,
                output_tokens=reply.usage.completion_tokens,
            )
        except ValueError:
            raise ValueError("The local model returned an invalid completion") from None


class _ProviderMessage(BaseModel):
    content: str


class _ProviderChoice(BaseModel):
    message: _ProviderMessage


class _ProviderUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0


class _ProviderCompletion(BaseModel):
    choices: Annotated[list[_ProviderChoice], Field(min_length=1, max_length=1)]
    usage: _ProviderUsage = Field(default_factory=_ProviderUsage)
