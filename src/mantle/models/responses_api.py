"""OpenAI's Responses API, spoken by models that offer no Chat Completions."""

from collections.abc import AsyncIterator, Mapping
from typing import Any

from .protocol import ModelRequest, ModelResponse, ProviderUnavailable, StreamDelta, ToolCall

_TEXT = "response.output_text.delta"
_THOUGHT = ("response.reasoning_summary_text.delta", "response.reasoning_text.delta")
_FINAL = ("response.completed", "response.incomplete")
_BROKEN = ("response.failed", "error")


def responses_payload(request: ModelRequest, *, stream: bool) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for message in request.messages:
        if message.role == "tool":
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": message.tool_call_id,
                    "output": message.content,
                }
            )
            continue
        if message.content:
            items.append({"role": message.role, "content": message.content})
        items.extend(
            {
                "type": "function_call",
                "call_id": call.id,
                "name": call.name,
                "arguments": call.arguments,
            }
            for call in message.tool_calls
        )
    # Nothing is kept at the provider: every request carries its whole conversation.
    payload: dict[str, Any] = {"model": request.model, "input": items, "store": False}
    if request.response_format == "json_object":
        payload["text"] = {"format": {"type": "json_object"}}
    if request.tools:
        payload["tools"] = [
            {
                "type": "function",
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
                "strict": False,
            }
            for tool in request.tools
        ]
    if request.max_output_tokens is not None:
        payload["max_output_tokens"] = max(16, request.max_output_tokens)
    if request.temperature is not None:
        payload["temperature"] = request.temperature
    if stream:
        payload["stream"] = True
    return payload


def _joined(item: Mapping[str, Any], field: str) -> str:
    return "".join(str(part.get("text") or "") for part in item.get(field) or [])


def responses_result(body: object) -> ModelResponse:
    if not isinstance(body, dict) or body.get("status") in ("failed", "cancelled"):
        raise ProviderUnavailable("Provider returned an invalid response")
    text: list[str] = []
    thought: list[str] = []
    calls: list[ToolCall] = []
    for item in body.get("output") or []:
        kind = item.get("type")
        if kind == "message":
            text.append(_joined(item, "content"))
        elif kind == "reasoning":
            thought.append(_joined(item, "summary") or _joined(item, "content"))
        elif kind == "function_call":
            calls.append(
                ToolCall(
                    str(item.get("call_id")), str(item.get("name")), item.get("arguments") or "{}"
                )
            )
    usage = body.get("usage") or {}
    why = (body.get("incomplete_details") or {}).get("reason")
    finish = "tool_calls" if calls else "stop"
    if body.get("status") == "incomplete":
        finish = "length" if why == "max_output_tokens" else str(why or "length")
    return ModelResponse(
        content="".join(text),
        input_tokens=int(usage.get("input_tokens") or 0),
        output_tokens=int(usage.get("output_tokens") or 0),
        cached_tokens=int((usage.get("input_tokens_details") or {}).get("cached_tokens") or 0),
        reasoning_tokens=int(
            (usage.get("output_tokens_details") or {}).get("reasoning_tokens") or 0
        ),
        reasoning="".join(thought),
        tool_calls=tuple(calls),
        finish_reason=finish,
        model=body.get("model"),
        request_id=body.get("id"),
    )


async def responses_deltas(
    events: AsyncIterator[tuple[str, dict[str, Any]]],
) -> AsyncIterator[StreamDelta]:
    final: ModelResponse | None = None
    async for event, data in events:
        kind = data.get("type", event)
        if kind == _TEXT and data.get("delta"):
            yield StreamDelta("token", data["delta"])
        elif kind in _THOUGHT and data.get("delta"):
            yield StreamDelta("reasoning", data["delta"])
        elif kind in _FINAL:
            final = responses_result(data.get("response"))
        elif kind in _BROKEN:
            raise ProviderUnavailable("Provider reported a stream error")
    if final is None:
        raise ProviderUnavailable("Provider stream ended early")
    yield StreamDelta("done", response=final)
