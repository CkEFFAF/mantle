"""Exercise the local wire contract with an encoder that never reads real user data."""

import asyncio
import os
import socket
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import httpx2
import pytest
import uvicorn

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.models.embedding import (
    BGE,
    DIMENSIONS,
    QWEN,
    EmbeddingGateway,
    EmbeddingUnavailable,
    EmbedRequest,
    EmbedResult,
    LocalEmbedder,
)
from mantle.models.embedding_worker import create_worker
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.usage_fakes import InMemoryUsageStore


class FixtureEncoder:
    def embed(self, request: EmbedRequest) -> EmbedResult:
        return EmbedResult(
            model=QWEN,
            vectors=[(1.0,) + (0.0,) * (DIMENSIONS - 1) for _ in request.texts],
            input_tokens=9,
        )


async def test_local_queries_validate_model_and_meter_cpu_usage() -> None:
    clock = FakeClock(datetime(2026, 12, 11, tzinfo=UTC))
    usage = InMemoryUsageStore(InMemoryEventLog(clock))
    transport = httpx2.ASGITransport(app=create_worker(FixtureEncoder()))
    local = LocalEmbedder(Path("/fixture/mantle.sock"), transport=transport)
    tenant = TenantContext(UUID(int=1))
    result = await EmbeddingGateway(local, usage, clock).embed(
        tenant, ["练习内容", "fixture query"], purpose="query"
    )
    assert len(result) == 2 and len(result[0].vector) == DIMENSIONS
    assert result[0].model == QWEN
    (row,) = await usage.totals(tenant, "model", clock.now(), clock.now() + timedelta(hours=1))
    assert row.key == QWEN and row.input_tokens == 9 and row.cost == {"usd": Decimal(0)}
    assert not await usage.totals(
        TenantContext(UUID(int=2)), "model", clock.now(), clock.now() + timedelta(hours=1)
    )

    wrong_model = LocalEmbedder(Path("/fixture/mantle.sock"), BGE, transport=transport)
    with pytest.raises(EmbeddingUnavailable, match="unexpected batch"):
        await wrong_model.embed(["fixture document"])


async def test_worker_errors_never_echo_input() -> None:
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=create_worker(FixtureEncoder())),
        base_url="http://mantle-embed",
    ) as client:
        response = await client.post("/embed", json={"texts": ["placeholder"], "unexpected": "x"})
        assert response.status_code == 422
        assert response.json() == {"error": "Invalid embedding request"}


@pytest.mark.skipif(os.name != "posix", reason="POSIX embedding socket")
async def test_gateway_talks_to_the_worker_through_a_unix_socket(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    with socket.socket(getattr(socket, "AF_UNIX"), socket.SOCK_STREAM) as listener:
        listener.bind(str(path))
        listener.listen(4)
        server = uvicorn.Server(uvicorn.Config(create_worker(FixtureEncoder()), lifespan="off"))
        running = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(5):
                while not server.started:
                    await asyncio.sleep(0.01)
                result = await LocalEmbedder(path).embed(["socket fixture"])
                assert len(result.vectors) == 1 and result.vectors[0][0] == 1.0
        finally:
            server.should_exit = True
            await running
