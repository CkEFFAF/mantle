"""Embeddings from the local process or from the owner's Cloudflare account."""

import re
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
QUERY_INSTRUCTION = (
    "Instruct: Given a search query, retrieve relevant passages that answer the query\nQuery: "
)
CLOUDFLARE_URL = re.compile(r"https://api\.cloudflare\.com/client/v4/accounts/[0-9a-f]{32}/ai/v1")
CLOUDFLARE_MODELS: Final[dict[ModelName, str]] = {
    "Qwen/Qwen3-Embedding-0.6B": "@cf/qwen/qwen3-embedding-0.6b",
    "BAAI/bge-m3": "@cf/baai/bge-m3",
}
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
    """No configured embedding model could serve a batch."""


class EmbeddingNotConfigured(EmbeddingUnavailable):
    """This tenant has no embedding model at all."""


class EmbeddingRefused(EmbeddingUnavailable):
    """The provider does not accept the owner's token."""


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


class _CloudflareRow(BaseModel):
    index: int = Field(ge=0, lt=MAX_BATCH)
    embedding: Annotated[
        tuple[FiniteFloat, ...], Field(min_length=DIMENSIONS, max_length=DIMENSIONS)
    ]


class _CloudflareReply(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    data: Annotated[list[_CloudflareRow], Field(min_length=1, max_length=MAX_BATCH)]


class CloudflareEmbedder:
    """The same open models, run by Workers AI; vectors are interchangeable with local ones."""

    def __init__(
        self, base_url: str, api_key: str, client: httpx2.AsyncClient, model: ModelName = QWEN
    ) -> None:
        # The token may only ever travel to Cloudflare, whatever the stored address says.
        if CLOUDFLARE_URL.fullmatch(base_url) is None:
            raise EmbeddingUnavailable("The embedding account has an unexpected address")
        self._url = f"{base_url}/embeddings"
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._client = client
        self.model = model

    async def embed(
        self, texts: Sequence[str], *, purpose: EmbedPurpose = "document"
    ) -> EmbedResult:
        request = EmbedRequest(texts=list(texts), purpose=purpose)
        sent = request.texts
        if self.model == QWEN and purpose == "query":
            sent = [QUERY_INSTRUCTION + text for text in sent]
        try:
            response = await self._client.post(
                self._url,
                headers=self._headers,
                json={"model": CLOUDFLARE_MODELS[self.model], "input": sent},
                # Someone waits for a search; without an answer it falls back to words.
                timeout=3.0 if purpose == "query" else 30.0,
                follow_redirects=False,
            )
            if response.status_code in (401, 403):
                raise EmbeddingRefused("The embedding provider refused the token")
            response.raise_for_status()
            rows = _CloudflareReply.model_validate_json(response.content).data
        except (httpx2.HTTPError, ValidationError):
            raise EmbeddingUnavailable("The embedding provider is unavailable") from None
        vectors = {row.index: row.embedding for row in rows}
        if len(rows) != len(sent) or vectors.keys() != set(range(len(sent))):
            raise EmbeddingUnavailable("The embedding provider returned an unexpected batch")
        return EmbedResult(
            model=self.model,
            vectors=[vectors[index] for index in range(len(sent))],
            # The reply carries no token count, so usage shows an estimate.
            input_tokens=sum(max(1, len(text.encode()) // 3) for text in sent),
        )


class HostedSource(Protocol):
    async def find(self, ctx: TenantContext) -> tuple[UUID, Embedder] | None: ...

    async def reject(self, ctx: TenantContext, account_id: UUID) -> None: ...


class EmbeddingGateway:
    """Embed for a tenant with the account they connected, else with the local process.

    Local inference is recorded at zero cost without creating a provider account.
    """

    def __init__(
        self,
        encoder: Embedder | None,
        usage: UsageStore,
        clock: Clock,
        hosted: HostedSource | None = None,
    ) -> None:
        self._encoder = encoder
        self._hosted = hosted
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
        chosen = None if self._hosted is None else await self._hosted.find(ctx)
        account, encoder = chosen or (LOCAL_EMBEDDINGS_ACCOUNT, self._encoder)
        if encoder is None:
            raise EmbeddingNotConfigured("No embedding model is configured")
        started = self._clock.now()
        try:
            result = await encoder.embed(texts, purpose=purpose)
        except EmbeddingRefused:
            assert self._hosted is not None
            await self._hosted.reject(ctx, account)
            raise
        await self._usage.record(
            ctx,
            UsageEntry(
                ts=started,
                account_id=account,
                account_kind="instance" if chosen is None else "user",
                model=result.model,
                outcome="ok",
                input_tokens=result.input_tokens,
                cost=Decimal(0) if chosen is None else None,
                currency="usd" if chosen is None else None,
                scope_id=scope_id,
                latency_ms=max(0, int((self._clock.now() - started).total_seconds() * 1000)),
            ),
        )
        return [Embedding(result.model, vector) for vector in result.vectors]
