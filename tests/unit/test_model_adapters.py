"""Drive every provider adapter against the provider simulator, with no network."""

import json
from collections.abc import AsyncIterator

import pytest
from httpx2 import ASGITransport, AsyncClient, ConnectError, MockTransport, Request
from httpx2 import Response as HTTPResponse

from mantle.models.adapters import (
    AnthropicAdapter,
    DeepSeekAdapter,
    OpenAICompatibleAdapter,
    OpenCodeGoAdapter,
    adapter_for,
    rate_limits,
)
from mantle.models.protocol import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ProviderAuthError,
    ProviderRateLimited,
    ProviderRequestError,
    ProviderUnavailable,
    StreamDelta,
    ToolSpec,
)
from mantle.models.replay import request_hash
from sim.provider import RATE_LIMITED_MODEL, REJECTED_KEY, UNAVAILABLE_MODEL
from sim.provider import app as provider_app

KEY = "synthetic-test-credential"
SEARCH = ToolSpec("search", "Search the notes", {"type": "object", "properties": {}})


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=provider_app)) as http:
        yield http


def _adapters(http: AsyncClient) -> dict[str, OpenAICompatibleAdapter | AnthropicAdapter]:
    return {
        "openai": adapter_for("openai", "http://sim/v1", KEY, http),
        "deepseek": adapter_for("deepseek", "http://sim", KEY, http),
        "opencode_go": adapter_for("opencode_go", "http://sim/inference/go/v1", KEY, http),
        "anthropic": adapter_for("anthropic", "http://sim", KEY, http),
    }


def _ask(model: str = "sim-chat", *, tools: tuple[ToolSpec, ...] = ()) -> ModelRequest:
    return ModelRequest(
        model,
        (ModelMessage("system", "Be brief."), ModelMessage("user", "What is on my list?")),
        tools=tools,
        max_output_tokens=256,
    )


async def _drain(stream: AsyncIterator[StreamDelta]) -> tuple[str, str, ModelResponse]:
    text, thought, final = [], [], None
    async for delta in stream:
        if delta.kind == "token":
            text.append(delta.text)
        elif delta.kind == "reasoning":
            thought.append(delta.text)
        else:
            final = delta.response
    assert final is not None
    return "".join(text), "".join(thought), final


@pytest.mark.parametrize("name", ["openai", "deepseek", "opencode_go", "anthropic"])
async def test_complete_and_stream_agree(client: AsyncClient, name: str) -> None:
    adapter = _adapters(client)[name]
    whole = await adapter.complete(_ask())
    assert whole.content.startswith("simulated-")
    assert whole.input_tokens > 0 and whole.output_tokens > 0
    assert whole.finish_reason in ("stop", "end_turn")
    assert whole.model == "sim-chat" and whole.request_id

    text, _, streamed = await _drain(adapter.stream(_ask()))
    assert text.strip() == streamed.content.strip() == whole.content
    assert (streamed.input_tokens, streamed.output_tokens) == (
        whole.input_tokens,
        whole.output_tokens,
    )
    assert (streamed.cached_tokens,) == (whole.cached_tokens,)


@pytest.mark.parametrize("name", ["openai", "deepseek", "anthropic"])
async def test_tool_calls_round_trip(client: AsyncClient, name: str) -> None:
    adapter = _adapters(client)[name]
    first = await adapter.complete(_ask(tools=(SEARCH,)))
    assert first.content == "" and len(first.tool_calls) == 1
    call = first.tool_calls[0]
    assert call.name == "search" and json.loads(call.arguments)["query"]

    _, _, streamed = await _drain(adapter.stream(_ask(tools=(SEARCH,))))
    assert streamed.tool_calls == first.tool_calls

    follow = ModelRequest(
        "sim-chat",
        (
            *_ask().messages,
            ModelMessage("assistant", "", first.tool_calls),
            ModelMessage("tool", "Milk and eggs", tool_call_id=call.id),
        ),
        tools=(SEARCH,),
    )
    answer = await adapter.complete(follow)
    assert answer.content.startswith("simulated-") and answer.tool_calls == ()


async def test_reasoning_text_is_kept_apart(client: AsyncClient) -> None:
    for adapter in (_adapters(client)["deepseek"], _adapters(client)["anthropic"]):
        whole = await adapter.complete(_ask("sim-reasoner"))
        assert whole.reasoning.startswith("thinking-")
        assert not whole.content.startswith("thinking-")
        _, thought, streamed = await _drain(adapter.stream(_ask("sim-reasoner")))
        assert thought == streamed.reasoning == whole.reasoning


async def test_anthropic_reports_cached_input(client: AsyncClient) -> None:
    whole = await _adapters(client)["anthropic"].complete(_ask())
    assert 0 < whole.cached_tokens < whole.input_tokens


@pytest.mark.parametrize("name", ["openai", "anthropic"])
async def test_errors_map_to_provider_errors(client: AsyncClient, name: str) -> None:
    adapter = _adapters(client)[name]
    with pytest.raises(ProviderRateLimited) as limited:
        await adapter.complete(_ask(RATE_LIMITED_MODEL))
    assert limited.value.retry_after_s == 7 and limited.value.retryable
    with pytest.raises(ProviderUnavailable):
        await _drain(adapter.stream(_ask(UNAVAILABLE_MODEL)))
    rejected = adapter_for(
        name, "http://sim/v1" if name == "openai" else "http://sim", REJECTED_KEY, client
    )
    with pytest.raises(ProviderAuthError):
        await rejected.complete(_ask())
    with pytest.raises(ProviderAuthError):
        await rejected.list_models()


async def test_unreachable_provider_is_unavailable() -> None:
    def refuse(request: Request) -> HTTPResponse:
        raise ConnectError("refused", request=request)

    async with AsyncClient(transport=MockTransport(refuse)) as offline:
        adapter = OpenAICompatibleAdapter("http://sim/v1", KEY, offline)
        with pytest.raises(ProviderUnavailable):
            await adapter.complete(_ask())
        with pytest.raises(ProviderUnavailable):
            await _drain(adapter.stream(_ask()))


async def test_model_lists_and_quotas(client: AsyncClient) -> None:
    adapters = _adapters(client)
    for adapter in adapters.values():
        assert "sim-chat" in await adapter.list_models()
    deepseek = adapters["deepseek"]
    assert isinstance(deepseek, DeepSeekAdapter)
    (balance,) = await deepseek.quotas()
    assert (balance.kind, balance.unit, balance.limit, balance.status) == (
        "balance",
        "cny",
        24.0,
        "ok",
    )
    opencode = adapters["opencode_go"]
    assert isinstance(opencode, OpenCodeGoAdapter)
    windows = {window.kind: window for window in await opencode.quotas()}
    assert set(windows) == {"rolling_5h", "weekly", "monthly"}
    assert windows["weekly"].status == "limited" and windows["rolling_5h"].status == "ok"
    assert windows["monthly"].resets_at is not None
    assert await adapters["anthropic"].quotas() == []


async def test_rate_limit_headers_are_read(client: AsyncClient) -> None:
    adapter = _adapters(client)["openai"]
    assert isinstance(adapter, OpenAICompatibleAdapter)
    await adapter.complete(_ask())
    assert adapter.last_limits.remaining_requests == 99
    anthropic = _adapters(client)["anthropic"]
    assert isinstance(anthropic, AnthropicAdapter)
    await anthropic.complete(_ask())
    assert anthropic.last_limits.remaining_requests == 49
    assert rate_limits({"x-ratelimit-remaining-requests": "0"}).remaining_requests == 0
    assert rate_limits({"retry-after": "soon"}).retry_after_s is None


async def test_adapters_need_a_known_name_and_a_base_url(client: AsyncClient) -> None:
    with pytest.raises(ProviderRequestError):
        adapter_for("openai_compat", None, KEY, client)
    with pytest.raises(ProviderRequestError):
        adapter_for("mystery", "http://sim", KEY, client)


async def test_opencode_go_uses_official_paths_and_session_header() -> None:
    received: list[str] = []
    sessions: list[str] = []

    def respond(request: Request) -> HTTPResponse:
        received.append(request.url.path)
        assert request.headers["User-Agent"] == "Mantle"
        if request.method == "POST":
            sessions.append(request.headers["x-opencode-session"])
            return HTTPResponse(
                200, json={"choices": [{"message": {"content": "Ready"}}], "usage": {}}
            )
        if request.url.path.endswith("/models"):
            return HTTPResponse(200, json={"data": [{"id": "fixture-chat"}]})
        return HTTPResponse(
            200,
            json={
                "usage": {
                    "rolling": {"percent": 32, "status": "ok", "resetsAt": "2026-12-11T00:00:00Z"}
                }
            },
        )

    async with AsyncClient(transport=MockTransport(respond)) as http:
        adapter = adapter_for("opencode_go", None, KEY, http)
        found = await adapter.list_models()
        assert found == ["fixture-chat"]
        (window,) = await adapter.quotas()
        assert window.used == 32 and window.resets_at is not None and window.details == {}
        result = await adapter.complete(
            ModelRequest("fixture-chat", _ask().messages, session_id="fixture-conversation")
        )
        assert result.content == "Ready"
        # The service refuses requests without a session, so work outside a chat gets one too.
        await adapter.complete(ModelRequest("fixture-chat", _ask().messages))
    assert received == [
        "/inference/go/v1/models",
        "/inference/go/v1/usage",
        "/inference/go/openai/v1/chat/completions",
        "/inference/go/openai/v1/chat/completions",
    ]
    assert sessions[0] == "fixture-conversation" and len(sessions[1]) == 64


@pytest.mark.parametrize("body", [[], {"usage": {}}, {"usage": {"rolling": {"percent": "NaN"}}}])
async def test_opencode_go_does_not_replace_usage_with_invalid_windows(body) -> None:
    async with AsyncClient(transport=MockTransport(lambda _: HTTPResponse(200, json=body))) as http:
        adapter = OpenCodeGoAdapter("http://sim", KEY, http)
        with pytest.raises(ProviderUnavailable, match="OpenCode Go"):
            await adapter.quotas()


async def test_opencode_go_keeps_legacy_proxy_contract() -> None:
    body = {
        "windows": {"5h": {"percent_used": 92, "status": "available"}},
        "extra_usage_enabled": False,
    }
    async with AsyncClient(transport=MockTransport(lambda _: HTTPResponse(200, json=body))) as http:
        (window,) = await OpenCodeGoAdapter("http://sim", KEY, http).quotas()
    assert (window.used, window.status, window.details) == (92, "near", {"extra_usage": False})


def test_new_request_fields_keep_old_hashes() -> None:
    plain = ModelRequest("sim", (ModelMessage("user", "hello"),))
    assert request_hash(plain) == request_hash(
        ModelRequest("sim", (ModelMessage("user", "hello", (), None),), "text", (), None, None)
    )
    assert request_hash(plain) != request_hash(ModelRequest("sim", plain.messages, tools=(SEARCH,)))
    assert request_hash(plain) != request_hash(ModelRequest("sim", plain.messages, temperature=0))


@pytest.mark.parametrize(
    ("name", "model", "thinker", "tools", "sent"),
    [
        ("deepseek", "deepseek-v4.1-flash", "deepseek-v4.1-flash", True, True),
        ("opencode_go", "deepseek-v4.1-flash", "deepseek-v4.1-flash", True, True),
        ("opencode_go", "deepseek-v4.1-flash", "glm-5.3-flash", True, False),
        ("opencode_go", "glm-5.3-flash", "glm-5.3-flash", True, False),
        ("opencode_go", "deepseek-v4.1-flash", "deepseek-v4.1-flash", False, False),
        ("openai_compat", "deepseek-v4.1-flash", "deepseek-v4.1-flash", True, False),
    ],
)
async def test_thinking_goes_back_only_to_the_model_that_wants_it(
    client: AsyncClient, name: str, model: str, thinker: str, tools: bool, sent: bool
) -> None:
    adapter = adapter_for(name, "http://sim/v1", KEY, client)
    assert isinstance(adapter, OpenAICompatibleAdapter)
    request = ModelRequest(
        model,
        (
            ModelMessage("user", "go"),
            ModelMessage("assistant", "", reasoning="hm", reasoning_model=thinker),
        ),
        tools=(ToolSpec("ls", "List", {"type": "object"}),) if tools else (),
    )
    asked, answered = adapter._payload(request, stream=False)["messages"]
    assert "reasoning_content" not in asked
    assert answered.get("reasoning_content") == ("hm" if sent else None)
