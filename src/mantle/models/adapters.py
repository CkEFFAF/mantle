"""Provider adapters: OpenAI-compatible (OpenAI, DeepSeek, OpenCode Go) and Anthropic.

Adapters receive the decrypted credential only for the duration of a call and never
log request or response bodies. Errors are mapped to the ``ProviderError`` family so
the router can decide whether another binding may help.
"""

import json
from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from hashlib import sha256
from typing import Any, Literal, cast

import httpx2

from .go_catalog import described
from .hosted_completion import OPENAI_BASE_URL, parse_hosted_result
from .protocol import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ProviderAuthError,
    ProviderError,
    ProviderRateLimited,
    ProviderRequestError,
    ProviderUnavailable,
    QuotaObservation,
    RateLimits,
    StreamDelta,
    ToolCall,
    returned_thinking,
)
from .responses_api import responses_deltas, responses_payload, responses_result

type AdapterName = Literal["openai_compat", "openai", "deepseek", "opencode_go", "anthropic"]
_GO_ROOT = "https://opencode.ai/inference/go"
DEFAULT_BASE_URLS: dict[str, str | None] = {
    "openai": OPENAI_BASE_URL,
    "deepseek": "https://api.deepseek.com",
    "anthropic": "https://api.anthropic.com",
    "openai_compat": None,
    "opencode_go": f"{_GO_ROOT}/openai/v1",
}
ANTHROPIC_VERSION = "2023-06-01"
_DEFAULT_MAX_TOKENS = 4096
_REQUEST_HEADERS = (
    "x-ratelimit-remaining-requests",
    "anthropic-ratelimit-requests-remaining",
)
_TOKEN_HEADERS = (
    "x-ratelimit-remaining-tokens",
    "anthropic-ratelimit-tokens-remaining",
)


def _number(value: object) -> float | None:
    try:
        return None if value is None else float(cast(str, value))
    except (TypeError, ValueError):
        return None


def rate_limits(headers: Mapping[str, str]) -> RateLimits:
    def whole(name: str) -> int | None:
        value = _number(headers.get(name))
        return None if value is None else int(value)

    def first(*names: str) -> int | None:
        return next((found for name in names if (found := whole(name)) is not None), None)

    return RateLimits(
        remaining_requests=first(*_REQUEST_HEADERS),
        remaining_tokens=first(*_TOKEN_HEADERS),
        retry_after_s=_number(headers.get("retry-after")),
    )


def _raise_for(response: httpx2.Response) -> None:
    status = response.status_code
    if status < 400:
        return
    if status in (401, 403):
        raise ProviderAuthError("Provider rejected the credential")
    if status == 429:
        raise ProviderRateLimited(rate_limits(response.headers).retry_after_s)
    if status >= 500 or status in (408, 409):
        raise ProviderUnavailable(f"Provider returned {status}")
    raise ProviderRequestError(f"Provider rejected the request ({status})")


async def _sse(lines: AsyncIterator[str]) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    event = "message"
    async for line in lines:
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data = line[5:].strip()
            if data == "[DONE]":
                return
            try:
                parsed = json.loads(data)
            except json.JSONDecodeError:
                raise ProviderUnavailable("Provider sent an unreadable stream") from None
            if isinstance(parsed, dict):
                yield event, parsed
        elif not line:
            event = "message"


class OpenAICompatibleAdapter:
    """Chat Completions with tool calls, JSON mode, streaming and usage."""

    name = "openai_compat"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        client: httpx2.AsyncClient,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._metadata_base = self._base
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._client = client
        self.last_limits = RateLimits()

    @staticmethod
    def _message(message: ModelMessage) -> dict[str, Any]:
        body: dict[str, Any] = {"role": message.role, "content": message.content}
        if message.tool_calls:
            body["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": call.arguments},
                }
                for call in message.tool_calls
            ]
        if message.tool_call_id is not None:
            body["tool_call_id"] = message.tool_call_id
        return body

    def _thinking(self, request: ModelRequest, message: ModelMessage) -> dict[str, str]:
        thought = returned_thinking(self.name, request.model, request, message)
        return {"reasoning_content": thought} if thought else {}

    def _payload(self, request: ModelRequest, *, stream: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": request.model,
            "messages": [
                {**self._message(message), **self._thinking(request, message)}
                for message in request.messages
            ],
        }
        if request.response_format == "json_object":
            payload["response_format"] = {"type": "json_object"}
        if request.tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.parameters,
                    },
                }
                for tool in request.tools
            ]
        if request.hosted_fallback:
            if (
                stream
                or self._base != OPENAI_BASE_URL
                or request.max_output_tokens is None
                or request.max_output_tokens < 1
                or request.tools
            ):
                raise ProviderRequestError("Hosted fallback requires a bounded OpenAI text request")
            payload["max_completion_tokens"] = request.max_output_tokens
            payload["service_tier"] = "default"
            payload["store"] = False
        elif request.max_output_tokens is not None:
            payload["max_tokens"] = request.max_output_tokens
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if stream:
            payload["stream"] = True
            payload["stream_options"] = {"include_usage": True}
        return payload

    @staticmethod
    def _usage(usage: Mapping[str, Any] | None) -> tuple[int, int, int, int]:
        usage = usage or {}
        prompt = cast(Mapping[str, Any], usage.get("prompt_tokens_details") or {})
        completion = cast(Mapping[str, Any], usage.get("completion_tokens_details") or {})
        cached = prompt.get("cached_tokens") or usage.get("prompt_cache_hit_tokens") or 0
        return (
            int(usage.get("prompt_tokens") or 0),
            int(usage.get("completion_tokens") or 0),
            int(cached),
            int(completion.get("reasoning_tokens") or 0),
        )

    def _chat_headers(self, request: ModelRequest) -> dict[str, str]:
        return self._headers

    async def complete(self, request: ModelRequest) -> ModelResponse:
        try:
            response = await self._client.post(
                f"{self._base}/chat/completions",
                headers=self._chat_headers(request),
                json=self._payload(request, stream=False),
                follow_redirects=False if request.hosted_fallback else httpx2.USE_CLIENT_DEFAULT,
            )
        except httpx2.HTTPError:
            raise ProviderUnavailable("Provider could not be reached") from None
        self.last_limits = rate_limits(response.headers)
        _raise_for(response)
        try:
            body = response.json()
        except ValueError:
            raise ProviderUnavailable("Provider returned an unreadable completion") from None
        if request.hosted_fallback:
            return parse_hosted_result(body)
        if not isinstance(body, dict):
            raise ProviderUnavailable("Provider returned an invalid completion")
        usage = body.get("usage")
        choice = (body.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        calls = tuple(
            ToolCall(
                str(call.get("id")),
                str((call.get("function") or {}).get("name")),
                str((call.get("function") or {}).get("arguments") or "{}"),
            )
            for call in message.get("tool_calls") or []
        )
        prompt, completion, cached, reasoning = self._usage(usage)
        return ModelResponse(
            content=message.get("content") or "",
            input_tokens=prompt,
            output_tokens=completion,
            cached_tokens=cached,
            reasoning_tokens=reasoning,
            reasoning=message.get("reasoning_content") or "",
            tool_calls=calls,
            finish_reason=choice.get("finish_reason") or "stop",
            model=body.get("model"),
            request_id=body.get("id"),
        )

    async def stream(self, request: ModelRequest) -> AsyncIterator[StreamDelta]:
        content: list[str] = []
        reasoning: list[str] = []
        calls: dict[int, dict[str, str]] = {}
        usage: Mapping[str, Any] | None = None
        finish = "stop"
        model: str | None = None
        request_id: str | None = None
        try:
            async with self._client.stream(
                "POST",
                f"{self._base}/chat/completions",
                headers=self._chat_headers(request),
                json=self._payload(request, stream=True),
            ) as response:
                self.last_limits = rate_limits(response.headers)
                if response.status_code >= 400:
                    await response.aread()
                    _raise_for(response)
                async for _, chunk in _sse(response.aiter_lines()):
                    model = chunk.get("model") or model
                    request_id = chunk.get("id") or request_id
                    usage = chunk.get("usage") or usage
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        if text := delta.get("content"):
                            content.append(text)
                            yield StreamDelta("token", text)
                        if thought := delta.get("reasoning_content"):
                            reasoning.append(thought)
                            yield StreamDelta("reasoning", thought)
                        for call in delta.get("tool_calls") or []:
                            slot = calls.setdefault(
                                int(call.get("index", 0)), {"id": "", "name": "", "arguments": ""}
                            )
                            function = call.get("function") or {}
                            slot["id"] = call.get("id") or slot["id"]
                            slot["name"] = function.get("name") or slot["name"]
                            slot["arguments"] += function.get("arguments") or ""
                        finish = choice.get("finish_reason") or finish
        except httpx2.HTTPError:
            raise ProviderUnavailable("Provider stream was interrupted") from None
        prompt, completion, cached, reasoning_tokens = self._usage(usage)
        yield StreamDelta(
            "done",
            response=ModelResponse(
                content="".join(content),
                input_tokens=prompt,
                output_tokens=completion,
                cached_tokens=cached,
                reasoning_tokens=reasoning_tokens,
                reasoning="".join(reasoning),
                tool_calls=tuple(
                    ToolCall(slot["id"], slot["name"], slot["arguments"] or "{}")
                    for _, slot in sorted(calls.items())
                ),
                finish_reason=finish,
                model=model,
                request_id=request_id,
            ),
        )

    async def _get(self, path: str) -> Any:
        try:
            response = await self._client.get(f"{self._metadata_base}{path}", headers=self._headers)
        except httpx2.HTTPError:
            raise ProviderUnavailable("Provider could not be reached") from None
        _raise_for(response)
        try:
            return response.json()
        except ValueError:
            raise ProviderUnavailable("Provider sent an unreadable response") from None

    async def list_models(self) -> list[str]:
        body = await self._get("/models")
        return sorted(str(item.get("id")) for item in body.get("data") or [] if item.get("id"))

    async def quotas(self) -> list[QuotaObservation]:
        return []


class DeepSeekAdapter(OpenAICompatibleAdapter):
    name = "deepseek"

    async def quotas(self) -> list[QuotaObservation]:
        body = await self._get("/user/balance")
        found: list[QuotaObservation] = []
        for info in body.get("balance_infos") or []:
            currency = str(info.get("currency", "")).lower()
            if currency not in ("cny", "usd"):
                continue
            found.append(
                QuotaObservation(
                    kind="balance",
                    used=None,
                    limit=_number(info.get("total_balance")),
                    unit=cast(Literal["cny", "usd"], currency),
                    status="ok" if body.get("is_available") else "limited",
                    details={
                        "granted": _number(info.get("granted_balance")),
                        "topped_up": _number(info.get("topped_up_balance")),
                    },
                )
            )
        return found


class OpenCodeGoAdapter(OpenAICompatibleAdapter):
    name = "opencode_go"

    def __init__(self, base_url: str, api_key: str, client: httpx2.AsyncClient) -> None:
        base = base_url.rstrip("/")
        official = base in (_GO_ROOT, f"{_GO_ROOT}/v1", f"{_GO_ROOT}/openai/v1")
        super().__init__(f"{_GO_ROOT}/openai/v1" if official else base, api_key, client)
        if official:
            self._metadata_base = f"{_GO_ROOT}/v1"
        self._headers["User-Agent"] = "Mantle"
        # Models from other vendors keep their own interface next to Chat Completions.
        root = self._base.removesuffix("/v1").removesuffix("/openai")
        self._messages = AnthropicAdapter(f"{root}/anthropic", api_key, client)

    async def complete(self, request: ModelRequest) -> ModelResponse:
        if request.api == "messages":
            self._messages.extra_headers = self._chat_headers(request)
            try:
                return await self._messages.complete(request)
            finally:
                self.last_limits = self._messages.last_limits
        if request.api != "responses":
            return await super().complete(request)
        try:
            response = await self._client.post(
                f"{self._base}/responses",
                headers=self._chat_headers(request),
                json=responses_payload(request, stream=False),
            )
        except httpx2.HTTPError:
            raise ProviderUnavailable("Provider could not be reached") from None
        self.last_limits = rate_limits(response.headers)
        _raise_for(response)
        try:
            body = response.json()
        except ValueError:
            raise ProviderUnavailable("Provider returned an unreadable response") from None
        return responses_result(body)

    async def stream(self, request: ModelRequest) -> AsyncIterator[StreamDelta]:
        if request.api == "messages":
            self._messages.extra_headers = self._chat_headers(request)
            try:
                async for delta in self._messages.stream(request):
                    yield delta
            finally:
                self.last_limits = self._messages.last_limits
            return
        if request.api != "responses":
            async for delta in super().stream(request):
                yield delta
            return
        try:
            async with self._client.stream(
                "POST",
                f"{self._base}/responses",
                headers=self._chat_headers(request),
                json=responses_payload(request, stream=True),
            ) as response:
                self.last_limits = rate_limits(response.headers)
                if response.status_code >= 400:
                    await response.aread()
                    _raise_for(response)
                async for delta in responses_deltas(_sse(response.aiter_lines())):
                    yield delta
        except httpx2.HTTPError:
            raise ProviderUnavailable("Provider stream was interrupted") from None

    def _chat_headers(self, request: ModelRequest) -> dict[str, str]:
        # OpenCode Go refuses requests without a session. Work outside a conversation shares one
        # per opening message, so repeated jobs still reach the same prompt cache.
        session = request.session_id
        if session is None:
            opening = request.messages[0].content if request.messages else ""
            session = sha256(f"{request.model}\n{opening}".encode()).hexdigest()
        return {**self._headers, "x-opencode-session": session}

    async def list_models(self) -> list[str]:
        """Names Mantle can use: the list also holds embedding and decision models."""
        body = await self._get("/models")
        return sorted(
            str(item.get("id"))
            for item in body.get("data") or []
            if item.get("id") and ("type" not in item or described(item) is not None)
        )

    async def quotas(self) -> list[QuotaObservation]:
        body = await self._get("/usage")
        if not isinstance(body, dict):
            raise ProviderUnavailable("OpenCode Go sent an invalid usage response")
        official = "usage" in body
        windows = body.get("usage" if official else "windows")
        if not isinstance(windows, dict):
            raise ProviderUnavailable("OpenCode Go sent an invalid usage response")
        extra = body.get("extra_usage_enabled")
        found: list[QuotaObservation] = []
        names = (
            ("rolling" if official else "5h", "rolling_5h"),
            ("weekly", "weekly"),
            ("monthly", "monthly"),
        )
        for name, kind in names:
            window = windows.get(name)
            if not isinstance(window, dict):
                continue
            percent = window.get("percent" if official else "percent_used")
            used = _number(percent)
            if isinstance(percent, bool) or used is None or not 0 <= used <= 100:
                continue
            limited = window.get("status") in ("rate-limited", "limited") or used >= 100
            status: Literal["ok", "near", "limited"] = (
                "limited" if limited else "near" if used >= 90 else "ok"
            )
            resets = window.get("resetsAt" if official else "resets_at")
            try:
                reset_at = datetime.fromisoformat(resets) if isinstance(resets, str) else None
            except ValueError:
                continue
            if reset_at is not None and reset_at.utcoffset() is None:
                continue
            found.append(
                QuotaObservation(
                    kind=cast(Literal["rolling_5h", "weekly", "monthly"], kind),
                    used=used,
                    limit=100.0,
                    unit="percent",
                    status=status,
                    resets_at=reset_at,
                    details={"extra_usage": extra} if isinstance(extra, bool) else {},
                )
            )
        if not found:
            raise ProviderUnavailable("OpenCode Go sent no recognized usage windows")
        return found


class AnthropicAdapter:
    """Messages API with tools, thinking text, streaming and prompt cache usage."""

    def __init__(self, base_url: str, api_key: str, client: httpx2.AsyncClient) -> None:
        self._base = base_url.rstrip("/")
        self._headers = {
            "x-api-key": api_key,
            "anthropic-version": ANTHROPIC_VERSION,
        }
        self.extra_headers: Mapping[str, str] = {}
        self._client = client
        self.last_limits = RateLimits()

    @staticmethod
    def _payload(request: ModelRequest, *, stream: bool) -> dict[str, Any]:
        system = "\n\n".join(
            m.content for m in request.messages if m.role in ("system", "developer")
        )
        messages: list[dict[str, Any]] = []
        for message in request.messages:
            if message.role in ("system", "developer"):
                continue
            if message.role == "tool":
                block: dict[str, Any] = {
                    "type": "tool_result",
                    "tool_use_id": message.tool_call_id,
                    "content": message.content,
                }
                messages.append({"role": "user", "content": [block]})
                continue
            blocks: list[dict[str, Any]] = []
            if message.content:
                blocks.append({"type": "text", "text": message.content})
            for call in message.tool_calls:
                try:
                    arguments = json.loads(call.arguments or "{}")
                except json.JSONDecodeError:
                    arguments = {}
                blocks.append(
                    {"type": "tool_use", "id": call.id, "name": call.name, "input": arguments}
                )
            messages.append({"role": message.role, "content": blocks})
        limit = request.max_output_tokens or _DEFAULT_MAX_TOKENS
        payload: dict[str, Any] = {"model": request.model, "messages": messages}
        payload["max_tokens"] = limit
        if system:
            payload["system"] = system
        if request.tools:
            payload["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.parameters}
                for t in request.tools
            ]
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if stream:
            payload["stream"] = True
        return payload

    async def complete(self, request: ModelRequest) -> ModelResponse:
        try:
            response = await self._client.post(
                f"{self._base}/v1/messages",
                headers={**self.extra_headers, **self._headers},
                json=self._payload(request, stream=False),
            )
        except httpx2.HTTPError:
            raise ProviderUnavailable("Provider could not be reached") from None
        self.last_limits = rate_limits(response.headers)
        _raise_for(response)
        body = response.json()
        text: list[str] = []
        thinking: list[str] = []
        calls: list[ToolCall] = []
        for block in body.get("content") or []:
            if block.get("type") == "text":
                text.append(block.get("text") or "")
            elif block.get("type") == "thinking":
                thinking.append(block.get("thinking") or "")
            elif block.get("type") == "tool_use":
                calls.append(
                    ToolCall(
                        str(block.get("id")), str(block.get("name")), json.dumps(block.get("input"))
                    )
                )
        usage = body.get("usage") or {}
        return ModelResponse(
            content="".join(text),
            input_tokens=int(usage.get("input_tokens") or 0)
            + int(usage.get("cache_read_input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            cached_tokens=int(usage.get("cache_read_input_tokens") or 0),
            reasoning="".join(thinking),
            tool_calls=tuple(calls),
            finish_reason=body.get("stop_reason") or "stop",
            model=body.get("model"),
            request_id=body.get("id"),
        )

    async def stream(self, request: ModelRequest) -> AsyncIterator[StreamDelta]:
        text: list[str] = []
        thinking: list[str] = []
        blocks: dict[int, dict[str, str]] = {}
        input_tokens = cached = output_tokens = 0
        finish = "stop"
        model: str | None = None
        request_id: str | None = None
        try:
            async with self._client.stream(
                "POST",
                f"{self._base}/v1/messages",
                headers={**self.extra_headers, **self._headers},
                json=self._payload(request, stream=True),
            ) as response:
                self.last_limits = rate_limits(response.headers)
                if response.status_code >= 400:
                    await response.aread()
                    _raise_for(response)
                async for event, data in _sse(response.aiter_lines()):
                    kind = data.get("type", event)
                    if kind == "message_start":
                        message = data.get("message") or {}
                        model, request_id = message.get("model"), message.get("id")
                        usage = message.get("usage") or {}
                        cached = int(usage.get("cache_read_input_tokens") or 0)
                        input_tokens = int(usage.get("input_tokens") or 0) + cached
                    elif kind == "content_block_start":
                        block = data.get("content_block") or {}
                        if block.get("type") == "tool_use":
                            blocks[int(data.get("index", 0))] = {
                                "id": str(block.get("id")),
                                "name": str(block.get("name")),
                                "arguments": "",
                            }
                    elif kind == "content_block_delta":
                        delta = data.get("delta") or {}
                        if delta.get("type") == "text_delta":
                            text.append(delta.get("text") or "")
                            yield StreamDelta("token", delta.get("text") or "")
                        elif delta.get("type") == "thinking_delta":
                            thinking.append(delta.get("thinking") or "")
                            yield StreamDelta("reasoning", delta.get("thinking") or "")
                        elif delta.get("type") == "input_json_delta":
                            slot = blocks.get(int(data.get("index", 0)))
                            if slot is not None:
                                slot["arguments"] += delta.get("partial_json") or ""
                    elif kind == "message_delta":
                        finish = (data.get("delta") or {}).get("stop_reason") or finish
                        output_tokens = int((data.get("usage") or {}).get("output_tokens") or 0)
                    elif kind == "error":
                        raise ProviderUnavailable("Provider reported a stream error")
        except httpx2.HTTPError:
            raise ProviderUnavailable("Provider stream was interrupted") from None
        yield StreamDelta(
            "done",
            response=ModelResponse(
                content="".join(text),
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_tokens=cached,
                reasoning="".join(thinking),
                tool_calls=tuple(
                    ToolCall(slot["id"], slot["name"], slot["arguments"] or "{}")
                    for _, slot in sorted(blocks.items())
                ),
                finish_reason=finish,
                model=model,
                request_id=request_id,
            ),
        )

    async def list_models(self) -> list[str]:
        try:
            response = await self._client.get(f"{self._base}/v1/models", headers=self._headers)
        except httpx2.HTTPError:
            raise ProviderUnavailable("Provider could not be reached") from None
        _raise_for(response)
        return sorted(str(item.get("id")) for item in response.json().get("data") or [])

    async def quotas(self) -> list[QuotaObservation]:
        return []


type Adapter = OpenAICompatibleAdapter | AnthropicAdapter


def adapter_for(
    name: str, base_url: str | None, api_key: str, client: httpx2.AsyncClient
) -> Adapter:
    base = base_url or DEFAULT_BASE_URLS.get(name)
    if base is None:
        raise ProviderRequestError("This provider needs a base URL")
    if name == "anthropic":
        return AnthropicAdapter(base, api_key, client)
    if name == "deepseek":
        return DeepSeekAdapter(base, api_key, client)
    if name == "opencode_go":
        return OpenCodeGoAdapter(base, api_key, client)
    if name in ("openai", "openai_compat"):
        return OpenAICompatibleAdapter(base, api_key, client)
    raise ProviderRequestError("Unknown provider adapter")


__all__ = ["ProviderError", "adapter_for", "rate_limits"]
