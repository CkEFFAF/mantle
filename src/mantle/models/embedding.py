"""The local embedding protocol and the model gateway's Unix socket client."""

from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Final, Literal, Protocol
from uuid import UUID

import httpx2
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints, ValidationError

from mantle.core.protocol import Clock
from mantle.core.tenancy import TenantContext
from mantle.substrate.memory_protocol import Embedding
from mantle.substrate.usage_protocol import UsageEntry, UsageStore

type ModelName = Literal["Qwen/Qwen3-Embedding-0.6B", "BAAI/bge-m3"]
type EmbedPurpose = Literal["document", "query"]
QWEN: Final = "Qwen/Qwen3-Embedding-0.6B"
BGE: Final = "BAAI/bge-m3"
DIMENSIONS = 1024
MAX_BATCH = 16
MAX_TEXT = 16_000
LOCAL_EMBEDDINGS_ACCOUNT = UUID("bb6f3c6e-eaf2-53f4-b465-d125ec1bc958")


class EmbedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    texts: Annotated[
        list[Annotated[str, StringConstraints(min_length=1, max_length=MAX_TEXT)]],
        Field(min_length=1, max_length=MAX_BATCH),
    ]
    purpose: EmbedPurpose = "document"


class EmbedResult(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    model: ModelName
    vectors: Annotated[
        list[
            Annotated[tuple[FiniteFloat, ...], Field(min_length=DIMENSIONS, max_length=DIMENSIONS)]
        ],
        Field(min_length=1, max_length=MAX_BATCH),
    ]
    input_tokens: int = Field(ge=0)


class EmbeddingUnavailable(RuntimeError):
    """The configured local embedding process could not serve a batch."""


class Embedder(Protocol):
    @property
    def model(self) -> ModelName: ...

    async def embed(
        self, texts: Sequence[str], *, purpose: EmbedPurpose = "document"
    ) -> EmbedResult: ...


class LocalEmbedder:
    def __init__(
        self,
        socket_path: Path,
        model: ModelName = QWEN,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._socket = socket_path
        self.model = model
        self._transport = transport

    async def embed(
        self, texts: Sequence[str], *, purpose: EmbedPurpose = "document"
    ) -> EmbedResult:
        request = EmbedRequest(texts=list(texts), purpose=purpose)
        transport = self._transport or httpx2.AsyncHTTPTransport(uds=str(self._socket))
        timeout = 2.0 if purpose == "query" else 15.0
        try:
            async with httpx2.AsyncClient(
                transport=transport,
                base_url="http://mantle-embed",
                timeout=timeout,
                trust_env=False,
            ) as client:
                response = await client.post("/embed", json=request.model_dump(mode="json"))
                response.raise_for_status()
                result = EmbedResult.model_validate_json(response.content)
        except (httpx2.HTTPError, ValidationError):
            raise EmbeddingUnavailable("The local embedding process is unavailable") from None
        if result.model != self.model or len(result.vectors) != len(texts):
            raise EmbeddingUnavailable("The local embedding process returned an unexpected batch")
        return result


class EmbeddingGateway:
    """Attribute CPU inference to a tenant at zero cost without creating a provider account."""

    def __init__(self, encoder: Embedder, usage: UsageStore, clock: Clock) -> None:
        self._encoder = encoder
        self._usage = usage
        self._clock = clock

    async def embed(
        self,
        ctx: TenantContext,
        texts: Sequence[str],
        *,
        purpose: EmbedPurpose = "document",
        scope_id: str | None = None,
    ) -> list[Embedding]:
        if not texts:
            return []
        started = self._clock.now()
        result = await self._encoder.embed(texts, purpose=purpose)
        await self._usage.record(
            ctx,
            UsageEntry(
                ts=started,
                account_id=LOCAL_EMBEDDINGS_ACCOUNT,
                account_kind="instance",
                model=result.model,
                outcome="ok",
                input_tokens=result.input_tokens,
                cost=Decimal(0),
                currency="usd",
                scope_id=scope_id,
                latency_ms=max(0, int((self._clock.now() - started).total_seconds() * 1000)),
            ),
        )
        return [Embedding(result.model, vector) for vector in result.vectors]
