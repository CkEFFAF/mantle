"""Bounds for a catalog-certified, single OpenAI text completion."""

import re
from collections.abc import Mapping
from decimal import ROUND_CEILING, Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from .protocol import ModelResponse, ProviderUnavailable

HOSTED_TIMEOUT_S = 30
OPENAI_BASE_URL = "https://api.openai.com/v1"
_DATED_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9.-]*-[0-9]{4}-[0-9]{2}-[0-9]{2}")


def is_hosted_snapshot(model: str) -> bool:
    """An eligible model ID pins a dated OpenAI snapshot before any data is sent."""
    return _DATED_ID.fullmatch(model) is not None


class HostedPricing(BaseModel):
    """Administrator-verified context and standard-tier USD rates per million tokens."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    context_tokens: int = Field(ge=1, le=2_000_000, strict=True)
    input_usd: Decimal = Field(gt=0, le=1000, max_digits=10, decimal_places=6)
    output_usd: Decimal = Field(gt=0, le=1000, max_digits=10, decimal_places=6)

    @classmethod
    def in_catalog(cls, info: Mapping[str, JsonValue]) -> "HostedPricing | None":
        try:
            return cls.model_validate(info.get("hosted_fallback"))
        except ValidationError:
            return None

    def reserve_micros(self, output_tokens: int) -> int:
        # A request cannot bill more than the context window as input. Use the full input
        # price, including for cached tokens, and round up to the next microdollar.
        amount = self.context_tokens * self.input_usd + output_tokens * self.output_usd
        return int(amount.to_integral_value(rounding=ROUND_CEILING))

    def measured_micros(self, response: ModelResponse, max_output_tokens: int) -> int | None:
        if not (
            0 < response.input_tokens <= self.context_tokens
            and 0 <= response.output_tokens <= max_output_tokens
            and 0 <= response.cached_tokens <= response.input_tokens
            and 0 <= response.reasoning_tokens <= response.output_tokens
        ):
            return None
        amount = response.input_tokens * self.input_usd + response.output_tokens * self.output_usd
        return int(amount.to_integral_value(rounding=ROUND_CEILING))

    def usage_prices(self) -> tuple[JsonValue, ...]:
        return (
            {
                "from": "1970-01-01T00:00:00Z",
                "currency": "usd",
                "input": str(self.input_usd),
                "output": str(self.output_usd),
            },
        )


type TokenCount = Annotated[int, Field(ge=0, le=10_000_000)]


class _HostedPayload(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)


class _TokenDetails(_HostedPayload):
    cached_tokens: TokenCount = 0
    reasoning_tokens: TokenCount = 0


class _HostedUsage(_HostedPayload):
    prompt_tokens: TokenCount
    completion_tokens: TokenCount
    prompt_tokens_details: _TokenDetails | None = None
    completion_tokens_details: _TokenDetails | None = None


class _HostedMessage(_HostedPayload):
    content: str | None
    tool_calls: list[object] | None = None


class _HostedChoice(_HostedPayload):
    message: _HostedMessage
    finish_reason: Annotated[str, Field(min_length=1)]


class _HostedResult(_HostedPayload):
    model: Annotated[str, Field(min_length=1, max_length=128)]
    id: Annotated[str, Field(max_length=200)] | None = None
    service_tier: Literal["default"] | None = None
    usage: _HostedUsage
    choices: object = None


def parse_hosted_result(body: object) -> ModelResponse:
    try:
        result = _HostedResult.model_validate(body)
    except ValidationError:
        raise ProviderUnavailable("Hosted fallback returned an invalid completion") from None
    choice: _HostedChoice | None = None
    if isinstance(result.choices, list) and len(result.choices) == 1:
        try:
            candidate = _HostedChoice.model_validate(result.choices[0])
            if not candidate.message.tool_calls:
                choice = candidate
        except ValidationError:
            # The stable billing fields still allow settlement for an unusable choice.
            pass
    usage = result.usage
    return ModelResponse(
        content="" if choice is None else (choice.message.content or ""),
        input_tokens=usage.prompt_tokens,
        output_tokens=usage.completion_tokens,
        cached_tokens=0
        if usage.prompt_tokens_details is None
        else usage.prompt_tokens_details.cached_tokens,
        reasoning_tokens=0
        if usage.completion_tokens_details is None
        else usage.completion_tokens_details.reasoning_tokens,
        finish_reason="" if choice is None else choice.finish_reason,
        model=result.model,
        request_id=result.id,
    )
