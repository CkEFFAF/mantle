"""An opted-in loopback model endpoint for this device."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mantle_protocol.model_completion import LocalCompletionRequest, LocalCompletionResult


@dataclass(frozen=True, slots=True)
class LocalModel:
    base_url: str
    model: str

    def __post_init__(self) -> None:
        from mantle_protocol.model_completion import ModelName, loopback_base_url
        from pydantic import TypeAdapter

        object.__setattr__(self, "base_url", loopback_base_url(self.base_url))
        TypeAdapter(ModelName).validate_python(self.model)

    @classmethod
    def from_environment(cls) -> "LocalModel | None":
        model = os.getenv("MANTLE_DEVICE_LOCAL_MODEL")
        url = os.getenv("MANTLE_DEVICE_LOCAL_MODEL_URL")
        if not model or not url:
            return None
        try:
            return cls(url, model)
        except ValueError:
            return None

    async def complete(self, request: LocalCompletionRequest) -> LocalCompletionResult:
        import httpx
        from mantle_protocol.model_completion import MODEL_TIMEOUT_S, LocalCompletionResult

        async with httpx.AsyncClient(timeout=MODEL_TIMEOUT_S, trust_env=False) as client:
            response = await client.post(
                f"{self.base_url}/chat/completions", json=request.provider_body(self.model)
            )
            response.raise_for_status()
            return LocalCompletionResult.from_provider(response.json(), self.model)
