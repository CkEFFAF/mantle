import json
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import FastAPI, Header, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, JsonValue

from mantle.models.fakes import FakeModelGateway
from mantle.models.protocol import ModelMessage, ModelRequest, ToolCall
from mantle.models.replay import request_hash

app = FastAPI(title="Mantle provider simulator")
_model = FakeModelGateway()
_FIXTURE_TIME = 1796688000
REJECTED_KEY = "sim-rejected"
"""Any request carrying this credential is answered with 401."""
RATE_LIMITED_MODEL = "sim-rate-limited"
UNAVAILABLE_MODEL = "sim-unavailable"
MODELS = ("sim-chat", "sim-reasoner", RATE_LIMITED_MODEL, UNAVAILABLE_MODEL)


class FunctionCall(BaseModel):
    name: str
    arguments: str = "{}"


class ChatToolCall(BaseModel):
    id: str
    type: Literal["function"] = "function"
    function: FunctionCall


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant", "developer", "tool"]
    content: str | None = None
    tool_calls: list[ChatToolCall] = Field(default_factory=list)
    tool_call_id: str | None = None


class ResponseFormat(BaseModel):
    type: Literal["text", "json_object"] = "text"


class ChatFunction(BaseModel):
    name: str
    description: str = ""
    parameters: dict[str, JsonValue] = Field(default_factory=dict)


class ChatTool(BaseModel):
    type: Literal["function"] = "function"
    function: ChatFunction


class ChatRequest(BaseModel):
    model: str = Field(min_length=1)
    messages: list[ChatMessage] = Field(min_length=1)
    response_format: ResponseFormat = Field(default_factory=ResponseFormat)
    tools: list[ChatTool] = Field(default_factory=list)
    max_tokens: int | None = None
    temperature: float | None = None
    stream: bool = False


def _failure(model: str, key: str | None) -> JSONResponse | None:
    if key is not None and key.removeprefix("Bearer ").strip() == REJECTED_KEY:
        return JSONResponse({"error": {"message": "invalid key"}}, status_code=401)
    if model == RATE_LIMITED_MODEL:
        return JSONResponse(
            {"error": {"message": "slow down"}}, status_code=429, headers={"retry-after": "7"}
        )
    if model == UNAVAILABLE_MODEL:
        return JSONResponse({"error": {"message": "overloaded"}}, status_code=503)
    return None


async def _answer(
    model: str, messages: tuple[ModelMessage, ...], json_mode: bool, tools: list[str]
) -> tuple[str, str, ToolCall | None, int, int]:
    """Reply text, reasoning, an optional tool call and token counts.

    With tools offered and no tool result yet, the simulator calls the first tool.
    """
    request = ModelRequest(model, messages, "json_object" if json_mode else "text")
    completion = await _model.complete(request)
    key = request_hash(request)[:12]
    reasoning = f"thinking-{key}" if "reasoner" in model else ""
    call = None
    if tools and not any(message.role == "tool" for message in messages):
        call = ToolCall(f"call_{key}", tools[0], json.dumps({"query": key}))
    content = "" if call else completion.content
    return content, reasoning, call, completion.input_tokens, len(content.split()) + 1


def _messages(request: ChatRequest) -> tuple[ModelMessage, ...]:
    return tuple(
        ModelMessage(
            message.role,
            message.content or "",
            tuple(
                ToolCall(c.id, c.function.name, c.function.arguments) for c in message.tool_calls
            ),
            message.tool_call_id,
        )
        for message in request.messages
    )


def _sse(chunks: list[dict[str, Any]], *, done: bool) -> AsyncIterator[str]:
    async def lines() -> AsyncIterator[str]:
        for chunk in chunks:
            event = chunk.pop("_event", None)
            if event:
                yield f"event: {event}\n"
            yield f"data: {json.dumps(chunk)}\n\n"
        if done:
            yield "data: [DONE]\n\n"

    return lines()


@app.post("/inference/go/v1/chat/completions", include_in_schema=False)
@app.post("/inference/go/openai/v1/chat/completions", include_in_schema=False)
@app.post("/chat/completions", include_in_schema=False)
@app.post("/v1/chat/completions")
async def chat(
    request: ChatRequest,
    response: Response,
    authorization: str | None = Header(default=None),
) -> Any:
    if failure := _failure(request.model, authorization):
        return failure
    model_request = ModelRequest(
        model=request.model,
        messages=_messages(request),
        response_format=request.response_format.type,
    )
    content, reasoning, call, prompt, completion = await _answer(
        request.model,
        model_request.messages,
        request.response_format.type == "json_object",
        [tool.function.name for tool in request.tools],
    )
    request_id = f"chatcmpl-sim-{request_hash(model_request)[:12]}"
    headers = {
        "x-ratelimit-limit-requests": "100",
        "x-ratelimit-remaining-requests": "99",
        "x-ratelimit-reset-requests": "1s",
    }
    finish = "tool_calls" if call else "stop"
    tool_calls = (
        [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.arguments},
            }
        ]
        if call
        else []
    )
    usage = {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
        "completion_tokens_details": {"reasoning_tokens": len(reasoning.split())},
    }
    if request.stream:
        base = {
            "id": request_id,
            "object": "chat.completion.chunk",
            "created": _FIXTURE_TIME,
            "model": request.model,
        }
        chunks: list[dict[str, Any]] = []
        if reasoning:
            chunks.append(
                {**base, "choices": [{"index": 0, "delta": {"reasoning_content": reasoning}}]}
            )
        for word in content.split(" ") if content else []:
            chunks.append({**base, "choices": [{"index": 0, "delta": {"content": word + " "}}]})
        if call:
            half = len(call.arguments) // 2
            chunks.append(
                {
                    **base,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": call.id,
                                        "type": "function",
                                        "function": {
                                            "name": call.name,
                                            "arguments": call.arguments[:half],
                                        },
                                    }
                                ]
                            },
                        }
                    ],
                }
            )
            chunks.append(
                {
                    **base,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {"index": 0, "function": {"arguments": call.arguments[half:]}}
                                ]
                            },
                        }
                    ],
                }
            )
        chunks.append({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
        chunks.append({**base, "choices": [], "usage": usage})
        return StreamingResponse(
            _sse(chunks, done=True), media_type="text/event-stream", headers=headers
        )
    response.headers.update(headers)
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if reasoning:
        message["reasoning_content"] = reasoning
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": request_id,
        "object": "chat.completion",
        "created": _FIXTURE_TIME,
        "model": request.model,
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": usage,
    }


@app.get("/inference/go/v1/models", include_in_schema=False)
@app.get("/models", include_in_schema=False)
@app.get("/v1/models")
async def models(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> Any:
    if failure := _failure("", authorization or x_api_key):
        return failure
    return {"object": "list", "data": [{"id": name, "object": "model"} for name in MODELS]}


class AnthropicBlock(BaseModel):
    type: Literal["text", "tool_use", "tool_result"]
    text: str | None = None
    id: str | None = None
    name: str | None = None
    input: dict[str, JsonValue] | None = None
    tool_use_id: str | None = None
    content: str | None = None


class AnthropicMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str | list[AnthropicBlock]


class AnthropicTool(BaseModel):
    name: str
    description: str = ""
    input_schema: dict[str, JsonValue] = Field(default_factory=dict)


class AnthropicRequest(BaseModel):
    model: str = Field(min_length=1)
    messages: list[AnthropicMessage] = Field(min_length=1)
    max_tokens: int = Field(ge=1)
    system: str | None = None
    tools: list[AnthropicTool] = Field(default_factory=list)
    temperature: float | None = None
    stream: bool = False


@app.post("/v1/messages")
async def anthropic_messages(
    request: AnthropicRequest,
    x_api_key: str | None = Header(default=None),
    anthropic_version: str | None = Header(default=None),
) -> Any:
    if anthropic_version is None:
        return JSONResponse(
            {"type": "error", "error": {"type": "invalid_request_error"}}, status_code=400
        )
    if failure := _failure(request.model, x_api_key):
        return failure
    messages: list[ModelMessage] = (
        [ModelMessage("system", request.system)] if request.system else []
    )
    for message in request.messages:
        if isinstance(message.content, str):
            messages.append(ModelMessage(message.role, message.content))
            continue
        for block in message.content:
            if block.type == "tool_result":
                messages.append(ModelMessage("tool", block.content or "", (), block.tool_use_id))
            elif block.type == "text":
                messages.append(ModelMessage(message.role, block.text or ""))
    content, reasoning, call, prompt, completion = await _answer(
        request.model, tuple(messages), False, [tool.name for tool in request.tools]
    )
    request_id = f"msg_sim_{request_hash(ModelRequest(request.model, tuple(messages)))[:12]}"
    stop = "tool_use" if call else "end_turn"
    cached = prompt // 2
    blocks: list[dict[str, Any]] = []
    if reasoning:
        blocks.append({"type": "thinking", "thinking": reasoning, "signature": "sim"})
    if content:
        blocks.append({"type": "text", "text": content})
    if call:
        blocks.append(
            {
                "type": "tool_use",
                "id": call.id,
                "name": call.name,
                "input": json.loads(call.arguments),
            }
        )
    headers = {"anthropic-ratelimit-requests-remaining": "49"}
    if not request.stream:
        return JSONResponse(
            {
                "id": request_id,
                "type": "message",
                "role": "assistant",
                "model": request.model,
                "content": blocks,
                "stop_reason": stop,
                "usage": {
                    "input_tokens": prompt - cached,
                    "cache_read_input_tokens": cached,
                    "output_tokens": completion,
                },
            },
            headers=headers,
        )
    events: list[dict[str, Any]] = [
        {
            "_event": "message_start",
            "type": "message_start",
            "message": {
                "id": request_id,
                "type": "message",
                "role": "assistant",
                "model": request.model,
                "content": [],
                "usage": {
                    "input_tokens": prompt - cached,
                    "cache_read_input_tokens": cached,
                    "output_tokens": 1,
                },
            },
        },
    ]
    for index, part in enumerate(blocks):
        if part["type"] == "thinking":
            start: dict[str, Any] = {"type": "thinking", "thinking": ""}
            delta = {"type": "thinking_delta", "thinking": part["thinking"]}
        elif part["type"] == "text":
            start = {"type": "text", "text": ""}
            delta = {"type": "text_delta", "text": part["text"]}
        else:
            start = {"type": "tool_use", "id": part["id"], "name": part["name"], "input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(part["input"])}
        events.append(
            {
                "_event": "content_block_start",
                "type": "content_block_start",
                "index": index,
                "content_block": start,
            }
        )
        events.append(
            {
                "_event": "content_block_delta",
                "type": "content_block_delta",
                "index": index,
                "delta": delta,
            }
        )
        events.append(
            {"_event": "content_block_stop", "type": "content_block_stop", "index": index}
        )
    events.append(
        {
            "_event": "message_delta",
            "type": "message_delta",
            "delta": {"stop_reason": stop},
            "usage": {"output_tokens": completion},
        }
    )
    events.append({"_event": "message_stop", "type": "message_stop"})
    return StreamingResponse(
        _sse(events, done=False), media_type="text/event-stream", headers=headers
    )


@app.get("/v1/organization/usage/completions")
async def completion_usage() -> dict[str, object]:
    return {
        "object": "page",
        "data": [
            {
                "object": "bucket",
                "start_time": _FIXTURE_TIME - 86400,
                "end_time": _FIXTURE_TIME,
                "results": [
                    {
                        "object": "organization.usage.completions.result",
                        "input_tokens": 300,
                        "output_tokens": 100,
                        "num_model_requests": 10,
                    },
                ],
            },
        ],
        "has_more": False,
        "next_page": None,
    }


@app.get("/user/balance")
async def deepseek_balance() -> dict[str, object]:
    return {
        "is_available": True,
        "balance_infos": [
            {
                "currency": "CNY",
                "total_balance": "24.00",
                "granted_balance": "4.00",
                "topped_up_balance": "20.00",
            },
        ],
    }


@app.get("/inference/go/v1/usage")
async def opencode_usage() -> dict[str, object]:
    return {
        "usage": {
            "rolling": {"percent": 20, "status": "ok", "resetsAt": "2026-12-08T08:00:00Z"},
            "weekly": {
                "percent": 100,
                "status": "rate-limited",
                "resetsAt": "2026-12-14T00:00:00Z",
            },
            "monthly": {
                "percent": 45,
                "status": "ok",
                "resetsAt": "2027-01-01T00:00:00Z",
            },
        },
    }
