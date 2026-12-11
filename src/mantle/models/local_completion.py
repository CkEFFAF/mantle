"""Local generation for background profiles, with device-first placement."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from uuid import UUID

import httpx2
from mantle_protocol.model_completion import (
    MODEL_TIMEOUT_S,
    LocalCompletionRequest,
    LocalCompletionResult,
    ModelName,
    loopback_base_url,
)
from pydantic import TypeAdapter, ValidationError

from mantle.core.tenancy import TenantContext

from .protocol import ModelRequest, ProviderRequestError, ProviderUnavailable

LOCAL_CPU_ACCOUNT = UUID("35a6428e-306f-5478-bcd7-a19c9a7d24ea")
LOCAL_BACKGROUND_PROFILES = frozenset({"summarize", "distill"})


@dataclass(frozen=True, slots=True)
class LocalCandidate:
    account_id: UUID
    model: str
    invoke: Callable[[LocalCompletionRequest], Awaitable[LocalCompletionResult]]
    model_id: str | None = None


type DeviceCandidates = Callable[[TenantContext, UUID | None], Awaitable[list[LocalCandidate]]]


class LocalCompletion:
    def __init__(
        self,
        devices: DeviceCandidates,
        *,
        cpu_url: str | None,
        cpu_model: str | None,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        if (cpu_url is None) != (cpu_model is None):
            raise ValueError("Configure both the local model URL and the model name")
        self._devices = devices
        self._cpu: LocalCandidate | None = None
        if cpu_url is not None and cpu_model is not None:
            base = loopback_base_url(cpu_url)
            model = TypeAdapter(ModelName).validate_python(cpu_model)

            async def complete(request: LocalCompletionRequest) -> LocalCompletionResult:
                try:
                    async with httpx2.AsyncClient(
                        transport=transport, timeout=MODEL_TIMEOUT_S, trust_env=False
                    ) as client:
                        response = await client.post(
                            f"{base}/chat/completions", json=request.provider_body(model)
                        )
                        response.raise_for_status()
                        return LocalCompletionResult.from_provider(response.json(), model)
                except (httpx2.HTTPError, ValueError):
                    raise ProviderUnavailable("The server's local model is unavailable") from None

            self._cpu = LocalCandidate(LOCAL_CPU_ACCOUNT, model, complete)

    @staticmethod
    def prepare(request: ModelRequest) -> LocalCompletionRequest:
        if request.tools or any(message.tool_calls for message in request.messages):
            raise ProviderRequestError("Local background models accept text messages")
        try:
            return LocalCompletionRequest.model_validate(
                {
                    "messages": [
                        {"role": message.role, "content": message.content}
                        for message in request.messages
                    ],
                    "max_output_tokens": request.max_output_tokens or 1024,
                    "response_format": request.response_format,
                }
            )
        except ValidationError:
            raise ProviderRequestError("Invalid local model request") from None

    async def candidates(self, ctx: TenantContext, run_id: UUID | None) -> list[LocalCandidate]:
        devices = await self._devices(ctx, run_id)
        return devices if self._cpu is None else [*devices, self._cpu]
