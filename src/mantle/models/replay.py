import asyncio
import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict

from mantle.models.protocol import ModelGateway, ModelRequest, ModelResponse


def request_hash(request: ModelRequest) -> str:
    payload = json.dumps(asdict(request), sort_keys=True, separators=(",", ":"))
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
