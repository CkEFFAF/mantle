import asyncio
import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict

from mantle.models.protocol import ModelGateway, ModelRequest, ModelResponse

_OPTIONAL = ("tools", "max_output_tokens", "temperature", "tool_calls", "tool_call_id", "api")
_THINKING = ("reasoning", "reasoning_model")


def _without_unset(value: object) -> object:
    """Leave out optional fields that are unset, so older recordings keep their keys."""
    if isinstance(value, dict):
        return {
            key: _without_unset(item)
            for key, item in value.items()
            if not (key in _OPTIONAL and item in (None, (), []))
            and not (key in _THINKING and item == "")
        }
    if isinstance(value, (list, tuple)):
        return [_without_unset(item) for item in value]
    return value


def request_hash(request: ModelRequest) -> str:
    payload = json.dumps(_without_unset(asdict(request)), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class RecordingNotFound(LookupError):
    """A replay fixture is missing the requested model response."""


class RecordReplayModelGateway:
    """Record successful calls in memory. With no gateway, replay works offline."""

    def __init__(
        self,
        gateway: ModelGateway | None = None,
        *,
        recordings: Mapping[str, ModelResponse] | None = None,
    ) -> None:
        self._gateway = gateway
        self._recordings = dict(recordings or {})
        self._lock = asyncio.Lock()

    @property
    def recordings(self) -> dict[str, ModelResponse]:
        return self._recordings.copy()

    async def complete(self, request: ModelRequest) -> ModelResponse:
        key = request_hash(request)
        async with self._lock:
            if key in self._recordings:
                return self._recordings[key]
            if self._gateway is None:
                raise RecordingNotFound(key)
            response = await self._gateway.complete(request)
            self._recordings[key] = response
            return response
