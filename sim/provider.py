from typing import Literal

from fastapi import FastAPI, Response
from pydantic import BaseModel, Field

from mantle.models.fakes import FakeModelGateway
from mantle.models.protocol import ModelMessage, ModelRequest
from mantle.models.replay import request_hash

app = FastAPI(title="Mantle provider simulator")
_model = FakeModelGateway()
_FIXTURE_TIME = 1796688000


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant", "developer"]
    content: str


class ResponseFormat(BaseModel):
    type: Literal["text", "json_object"] = "text"


class ChatRequest(BaseModel):
    model: str = Field(min_length=1)
    messages: list[ChatMessage] = Field(min_length=1)
    response_format: ResponseFormat = Field(default_factory=ResponseFormat)
    stream: Literal[False] = False


@app.post("/inference/go/v1/chat/completions", include_in_schema=False)
@app.post("/v1/chat/completions")
async def chat(request: ChatRequest, response: Response) -> dict[str, object]:
    model_request = ModelRequest(
        model=request.model,
        messages=tuple(ModelMessage(message.role, message.content) for message in request.messages),
        response_format=request.response_format.type,
    )
    completion = await _model.complete(model_request)
    response.headers["x-ratelimit-limit-requests"] = "100"
    response.headers["x-ratelimit-remaining-requests"] = "99"
    response.headers["x-ratelimit-reset-requests"] = "1s"
    return {
        "id": f"chatcmpl-sim-{request_hash(model_request)[:12]}",
        "object": "chat.completion",
        "created": _FIXTURE_TIME,
        "model": request.model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": completion.content},
                "finish_reason": "stop",
            },
        ],
        "usage": {
            "prompt_tokens": completion.input_tokens,
            "completion_tokens": completion.output_tokens,
            "total_tokens": completion.input_tokens + completion.output_tokens,
        },
    }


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
        "windows": {
            "5h": {"percent_used": 20, "status": "available", "resets_at": "2026-12-08T08:00:00Z"},
            "weekly": {
                "percent_used": 100,
                "status": "limited",
                "resets_at": "2026-12-14T00:00:00Z",
            },
            "monthly": {
                "percent_used": 45,
                "status": "available",
                "resets_at": "2027-01-01T00:00:00Z",
            },
        },
        "extra_usage_enabled": False,
    }
