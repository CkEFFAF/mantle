"""The OpenCode Go list becomes catalog entries, and every listed interface is spoken."""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx2 import AsyncClient, ConnectError, MockTransport, Request, Response

from mantle.core.fakes import FakeClock
from mantle.gateway.go_catalog import LIST_URL, keep_go_catalog, refresh_go_catalog
from mantle.models.adapters import adapter_for
from mantle.models.go_catalog import merge
from mantle.models.protocol import (
    ChatApi,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ProviderUnavailable,
    ToolCall,
    ToolSpec,
)
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.providers_fakes import InMemoryProviderStore
from mantle.substrate.providers_protocol import CatalogModel, ProviderAccount

NOW = datetime(2026, 12, 23, 12, tzinfo=UTC)
ACCOUNT = UUID(int=1)


def listed(name: str, *apis: str, **changes: Any) -> dict[str, Any]:
    return {
        "id": name,
        "type": "chat",
        "modalities": {"input": ["text", "image/png"]},
        "capabilities": {
            "tools": {"supported": True},
            "reasoning": {"supported": True},
            "structured_output": True,
        },
        "limit": {"context": 1_000_000},
        "api": {api: {} for api in apis},
        "go": {"training": False},
        **changes,
    }


def old(name: str, **info: Any) -> CatalogModel:
    return CatalogModel("opencode_go", name, info, [], NOW - timedelta(days=7))


def test_the_list_becomes_catalog_entries() -> None:
    body = {
        "data": [
            listed("known", "chat-completions"),
            listed("claude", "messages"),
            listed("both", "messages", "chat-completions", recommended_api="chat-completions"),
            listed("stealth", "responses", go={"training": True}, capabilities={}, limit={}),
            listed("huge", "responses", limit={"context": 4_194_304}),
            listed("gemini", "generate-content"),
            listed("vectors", "embeddings", type="embedding"),
            "noise",
            {"id": 5},
        ]
    }
    known = [old("known", json=False, note="kept"), old("left", listed=True), old("by-hand")]
    rows = {row.model: row.info for row in merge(body, known, NOW)}
    assert set(rows) == {"known", "claude", "both", "stealth", "huge", "left"}
    assert rows["known"] == {
        "note": "kept", "api": "chat-completions", "tools": True, "json": True, "vision": True,
        "reasoning": True, "training": False, "listed": True, "retired": False,
        "context_window": 1_000_000,
    }  # fmt: skip
    assert rows["claude"]["api"] == "messages" and rows["claude"]["discovered"] is True
    assert rows["both"]["api"] == "chat-completions"
    assert rows["stealth"]["training"] is True and rows["stealth"]["json"] is False
    assert "context_window" not in rows["stealth"]
    assert rows["huge"]["context_window"] == 2_000_000
    assert rows["left"]["retired"] is True


@pytest.mark.parametrize("body", [None, [], {}, {"data": "x"}, {"data": []}, {"data": [{}]}])
def test_an_unreadable_list_changes_nothing(body: object) -> None:
    assert merge(body, [old("known", listed=True)], NOW) == []


async def test_refresh_uses_the_public_list_without_a_credential_and_survives_failure() -> None:
    store = InMemoryProviderStore(InMemoryEventLog(FakeClock(NOW)))
    app = FastAPI()
    replies: list[Callable[[], Response]] = [
        lambda: Response(200, json={"data": [listed("new", "messages")]}),
        lambda: Response(500),
        lambda: Response(200, text="<html>"),
    ]

    def respond(request: Request) -> Response:
        assert str(request.url) == LIST_URL
        assert "authorization" not in request.headers and "x-api-key" not in request.headers
        if not replies:
            raise ConnectError("offline")
        return replies.pop(0)()

    async with AsyncClient(transport=MockTransport(respond)) as http:
        app.state.provider_http = http
        for _ in range(4):
            await refresh_go_catalog(app, store, NOW)
            assert [m.model for m in await store.list_models()] == ["new"]


async def test_reading_models_refreshes_an_old_list_once_in_the_background() -> None:
    store = InMemoryProviderStore(InMemoryEventLog(FakeClock(NOW)))
    app = FastAPI()
    asked: list[str] = []

    def respond(request: Request) -> Response:
        asked.append(request.url.path)
        return Response(503)

    def account(adapter: Any) -> ProviderAccount:
        return ProviderAccount(
            ACCOUNT, "user", adapter, "Go", None, "…", "ok", None, NOW, {}, 1, ""
        )

    async with AsyncClient(transport=MockTransport(respond)) as http:
        app.state.provider_http = http
        keep_go_catalog(app, store, [account("openai")], [], NOW)
        assert not hasattr(app.state, "go_catalog_task")
        fresh = [CatalogModel("opencode_go", "m", {"listed": True}, [], NOW)]
        keep_go_catalog(app, store, [account("opencode_go")], fresh, NOW)
        assert not hasattr(app.state, "go_catalog_task")
        for later in (0, 5, 11):
            keep_go_catalog(
                app, store, [account("opencode_go")], [old("m")], NOW + timedelta(minutes=later)
            )
            await app.state.go_catalog_task
    assert len(asked) == 2


SEARCH = ToolSpec("search", "Search", {"type": "object"})


def ask(api: ChatApi) -> ModelRequest:
    return ModelRequest(
        "m",
        (
            ModelMessage("system", "Answer in JSON."),
            ModelMessage("user", "Find it"),
            ModelMessage("assistant", "", (ToolCall("c1", "search", '{"q":1}'),)),
            ModelMessage("tool", "found", tool_call_id="c1"),
        ),
        response_format="json_object",
        tools=(SEARCH,),
        max_output_tokens=200,
        session_id="talk",
        api=api,
    )


ANSWER = {
    "id": "resp_1",
    "model": "m",
    "status": "completed",
    "output": [
        {"type": "reasoning", "summary": [{"type": "summary_text", "text": "hm"}]},
        {"type": "message", "content": [{"type": "output_text", "text": '{"a":1}'}]},
        {"type": "function_call", "call_id": "c2", "name": "search", "arguments": '{"q":2}'},
    ],
    "usage": {
        "input_tokens": 9,
        "input_tokens_details": {"cached_tokens": 4},
        "output_tokens": 5,
        "output_tokens_details": {"reasoning_tokens": 2},
    },
}


def sse(*events: dict[str, Any]) -> str:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


async def test_responses_models_answer_whole_and_streamed() -> None:
    sent: list[dict[str, Any]] = []

    def respond(request: Request) -> Response:
        assert request.url.path == "/inference/go/openai/v1/responses"
        assert request.headers["x-opencode-session"] == "talk"
        sent.append(json.loads(request.content))
        if not sent[-1].get("stream"):
            return Response(200, json=ANSWER)
        return Response(
            200,
            text=sse(
                {"type": "response.reasoning_summary_text.delta", "delta": "hm"},
                {"type": "response.output_text.delta", "delta": '{"a":1}'},
                {"type": "response.completed", "response": ANSWER},
            ),
        )

    async with AsyncClient(transport=MockTransport(respond)) as http:
        adapter = adapter_for("opencode_go", None, "key", http)
        whole = await adapter.complete(ask("responses"))
        pieces = [piece async for piece in adapter.stream(ask("responses"))]
    assert whole == ModelResponse(
        '{"a":1}', 9, 5, 4, 2, "hm", (ToolCall("c2", "search", '{"q":2}'),), "tool_calls",
        "m", "resp_1",
    )  # fmt: skip
    assert [(p.kind, p.text) for p in pieces] == [
        ("reasoning", "hm"), ("token", '{"a":1}'), ("done", ""),
    ]  # fmt: skip
    assert pieces[-1].response == whole
    assert sent[0]["store"] is False and sent[0]["max_output_tokens"] == 200
    assert sent[0]["text"] == {"format": {"type": "json_object"}}
    assert sent[0]["tools"][0]["name"] == "search"
    assert sent[0]["input"] == [
        {"role": "system", "content": "Answer in JSON."},
        {"role": "user", "content": "Find it"},
        {"type": "function_call", "call_id": "c1", "name": "search", "arguments": '{"q":1}'},
        {"type": "function_call_output", "call_id": "c1", "output": "found"},
    ]


@pytest.mark.parametrize(
    "events",
    [
        [{"type": "response.output_text.delta", "delta": "half"}],
        [{"type": "response.failed", "response": {}}],
        [{"type": "error", "message": "private detail"}],
    ],
)
async def test_a_broken_responses_stream_is_a_failure(events: list[dict[str, Any]]) -> None:
    transport = MockTransport(lambda request: Response(200, text=sse(*events)))
    async with AsyncClient(transport=transport) as http:
        adapter = adapter_for("opencode_go", None, "key", http)
        with pytest.raises(ProviderUnavailable) as error:
            _ = [piece async for piece in adapter.stream(ask("responses"))]
    assert "private" not in str(error.value)


async def test_a_responses_answer_cut_short_says_so() -> None:
    cut = {
        "status": "incomplete",
        "incomplete_details": {"reason": "max_output_tokens"},
        "output": [],
    }
    transport = MockTransport(lambda request: Response(200, json=cut))
    async with AsyncClient(transport=transport) as http:
        reply = await adapter_for("opencode_go", None, "key", http).complete(ask("responses"))
    assert reply.finish_reason == "length" and reply.content == ""


async def test_messages_models_use_the_vendor_interface_with_a_session() -> None:
    def respond(request: Request) -> Response:
        assert request.url.path == "/inference/go/anthropic/v1/messages"
        assert request.headers["x-opencode-session"] == "talk"
        assert request.headers["x-api-key"] == "key"
        if json.loads(request.content).get("stream"):
            return Response(
                200,
                text=sse(
                    {
                        "type": "content_block_delta",
                        "delta": {"type": "text_delta", "text": "Ready"},
                    }
                ),
            )
        return Response(
            200,
            json={"content": [{"type": "text", "text": "Ready"}], "stop_reason": "end_turn"},
            headers={"anthropic-ratelimit-requests-remaining": "7"},
        )

    async with AsyncClient(transport=MockTransport(respond)) as http:
        adapter = adapter_for("opencode_go", None, "key", http)
        assert (await adapter.complete(ask("messages"))).content == "Ready"
        assert adapter.last_limits.remaining_requests == 7
        pieces = [piece async for piece in adapter.stream(ask("messages"))]
    assert pieces[0].text == "Ready" and pieces[-1].kind == "done"


async def test_the_connection_test_names_only_usable_models() -> None:
    body = {
        "data": [
            listed("chat", "responses"),
            listed("vectors", "embeddings", type="embedding"),
            {"id": "bare"},
        ]
    }
    transport = MockTransport(lambda request: Response(200, json=body))
    async with AsyncClient(transport=transport) as http:
        names = await adapter_for("opencode_go", None, "key", http).list_models()
    assert names == ["bare", "chat"]
