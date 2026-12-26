"""Semantic search on the owner's Cloudflare account, against a recorded reply shape."""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

import httpx2
import pytest
from pydantic import SecretBytes

from mantle import worker
from mantle.auth.credential_cipher import CredentialCipher
from mantle.core.fakes import FakeClock
from mantle.core.secrets import KeyRing
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.hosted_embeddings import OwnerEmbeddings
from mantle.models.embedding import (
    BGE,
    DIMENSIONS,
    QWEN,
    CloudflareEmbedder,
    EmbeddingGateway,
    EmbeddingNotConfigured,
    EmbeddingRefused,
    EmbeddingUnavailable,
    EmbedResult,
)
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.jobs_fakes import InMemoryJobQueue
from mantle.substrate.nightly_protocol import Night
from mantle.substrate.providers_fakes import InMemoryProviderStore
from mantle.substrate.providers_protocol import AccountChanges, AccountDraft, SealedSecret
from mantle.substrate.usage_fakes import InMemoryUsageStore

ALICE, BOB = TenantContext(UUID(int=1)), TenantContext(UUID(int=2))
ACCOUNT = UUID(int=9)
ADDRESS = f"https://api.cloudflare.com/client/v4/accounts/{'0a' * 16}/ai/v1"
KEY = "fixture-token"
VECTOR = [1.0] + [0.0] * (DIMENSIONS - 1)


class World:
    def __init__(self) -> None:
        self.clock = FakeClock(datetime(2026, 12, 23, tzinfo=UTC))
        events = InMemoryEventLog(self.clock)
        self.providers = InMemoryProviderStore(events)
        self.usage = InMemoryUsageStore(events)
        self.cipher = CredentialCipher(KeyRing(active=SecretBytes(b"k" * 32), previous={}))
        self.requests: list[httpx2.Request] = []
        self.status = 200
        self.rows: list[dict[str, object]] | None = None
        self.client = httpx2.AsyncClient(transport=httpx2.MockTransport(self.reply))

    async def reply(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        size = len(json.loads(request.content)["input"])
        rows = self.rows
        if rows is None:
            rows = [{"object": "embedding", "index": i, "embedding": VECTOR} for i in range(size)]
        return httpx2.Response(self.status, json={"object": "list", "data": rows})

    async def connect(self, **changes: object) -> None:
        sealed = self.cipher.encrypt(ACCOUNT, KEY.encode())
        secret = SealedSecret(sealed.ciphertext, sealed.key_id)
        draft = AccountDraft(ACCOUNT, "cloudflare", "Search", ADDRESS, secret, "…", **changes)  # type: ignore[arg-type]
        await self.providers.create(ALICE, draft, self.clock.now())

    def gateway(self, encoder=None) -> EmbeddingGateway:
        hosted = OwnerEmbeddings(self.providers, self.cipher, self.clock, QWEN, self.client)
        return EmbeddingGateway(encoder, self.usage, self.clock, hosted)


async def test_nightly_backfill_uses_only_the_owners_eligible_account() -> None:
    world = World()
    await world.connect()
    queue = InMemoryJobQueue()
    now = world.clock.now()
    for owner in (ALICE, BOB):
        await queue.enqueue(Night(owner.user_id, now.date()).jobs(now)[0], now)
    with (
        patch.object(worker, "PostgresJobQueue", return_value=queue),
        patch.object(worker, "PostgresProviderStore", return_value=world.providers),
        patch.object(worker.PostgresNightSchedule, "active", AsyncMock(return_value=True)),
        patch.object(worker, "maintain", new_callable=AsyncMock) as maintain,
    ):
        runner = worker.night_worker(MagicMock(), Settings(embedding_model=QWEN), world.clock)
        processed = await runner.run_once()
        assert processed == 2
    assert {call.args[1].user_id: call.args[-1] for call in maintain.await_args_list} == {
        ALICE.user_id: QWEN,
        BOB.user_id: None,
    }
    assert not world.requests


class Local:
    model = QWEN

    async def embed(self, texts, *, purpose="document"):
        return EmbedResult(model=QWEN, vectors=[tuple(VECTOR) for _ in texts], input_tokens=1)


async def test_an_owner_uses_their_own_account_and_others_do_not() -> None:
    world = World()
    with pytest.raises(EmbeddingNotConfigured):
        await world.gateway().embed(ALICE, ["过去的对话"])
    await world.connect()
    (found,) = await world.gateway(Local()).embed(ALICE, ["什么时候见老师"], purpose="query")
    assert (found.model, len(found.vector)) == (QWEN, DIMENSIONS)
    (sent,) = world.requests
    body = json.loads(sent.content)
    assert str(sent.url) == f"{ADDRESS}/embeddings"
    assert sent.headers["Authorization"] == f"Bearer {KEY}"
    assert body["model"] == "@cf/qwen/qwen3-embedding-0.6b"
    assert body["input"][0].startswith("Instruct: ") and body["input"][0].endswith("什么时候见老师")
    now = world.clock.now()
    (row,) = await world.usage.totals(
        ALICE, None, now, now + timedelta(hours=1), account_id=ACCOUNT
    )
    assert row.requests == 1 and row.input_tokens > 0 and not row.cost
    with pytest.raises(EmbeddingNotConfigured):
        await world.gateway().embed(BOB, ["别人的内容"])
    await world.gateway(Local()).embed(BOB, ["别人的内容"])
    assert len(world.requests) == 1


async def test_documents_are_sent_as_they_are_and_kept_in_order() -> None:
    world = World()
    await world.connect()
    second = [0.0, 1.0] + [0.0] * (DIMENSIONS - 2)
    world.rows = [{"index": 1, "embedding": second}, {"index": 0, "embedding": VECTOR}]
    first, last = await world.gateway().embed(ALICE, ["甲", "乙"])
    assert first.vector[0] == 1.0 and last.vector[1] == 1.0
    assert json.loads(world.requests[0].content)["input"] == ["甲", "乙"]


async def test_a_refused_token_is_marked_and_not_tried_again() -> None:
    world = World()
    await world.connect()
    world.status = 401
    with pytest.raises(EmbeddingRefused):
        await world.gateway().embed(ALICE, ["内容"])
    (account,) = await world.providers.list_accounts(ALICE)
    assert account.status == "invalid"
    with pytest.raises(EmbeddingNotConfigured):
        await world.gateway().embed(ALICE, ["内容"])
    assert len(world.requests) == 1
    # A new token makes it usable again.
    sealed = world.cipher.encrypt(ACCOUNT, b"another-token")
    changes = AccountChanges(secret=SealedSecret(sealed.ciphertext, sealed.key_id))
    await world.providers.update(ALICE, ACCOUNT, changes, account.version, world.clock.now())
    world.status = 200
    assert await world.gateway().embed(ALICE, ["内容"])


@pytest.mark.parametrize("status", (302, 429, 500))
async def test_outages_and_a_spent_allowance_are_temporary(status: int) -> None:
    world = World()
    await world.connect()
    world.status = status
    with pytest.raises(EmbeddingUnavailable) as failed:
        await world.gateway().embed(ALICE, ["内容"])
    assert not isinstance(failed.value, (EmbeddingRefused, EmbeddingNotConfigured))
    assert KEY not in str(failed.value) and "内容" not in str(failed.value)
    (account,) = await world.providers.list_accounts(ALICE)
    assert account.status == "unchecked" and len(world.requests) == 1


@pytest.mark.parametrize(
    "rows",
    (
        [],
        [{"index": 0, "embedding": [1.0]}],
        [{"index": 1, "embedding": VECTOR}],
        [{"index": 0, "embedding": VECTOR}] * 2,
    ),
)
async def test_an_unexpected_reply_never_reaches_the_index(rows) -> None:
    world = World()
    await world.connect()
    world.rows = rows
    with pytest.raises(EmbeddingUnavailable):
        await world.gateway().embed(ALICE, ["内容"])


@pytest.mark.parametrize(
    "address",
    (
        "",
        "https://example.invalid/client/v4/accounts/" + "0a" * 16 + "/ai/v1",
        ADDRESS + "/../../x",
        ADDRESS.replace("https", "http"),
        ADDRESS.replace("api.cloudflare.com", "api.cloudflare.com.example.invalid"),
    ),
)
async def test_the_token_only_travels_to_cloudflare(address: str) -> None:
    async with httpx2.AsyncClient() as client:
        with pytest.raises(EmbeddingUnavailable):
            CloudflareEmbedder(address, KEY, client)


async def test_the_instance_model_decides_which_model_is_asked() -> None:
    world = World()
    embedder = CloudflareEmbedder(ADDRESS, KEY, world.client, BGE)
    result = await embedder.embed(["查询"], purpose="query")
    body = json.loads(world.requests[0].content)
    assert (result.model, body["model"], body["input"]) == (BGE, "@cf/baai/bge-m3", ["查询"])


async def test_an_account_kept_for_certain_bots_is_not_used() -> None:
    world = World()
    await world.connect(allowed={"bots": [str(UUID(int=5))], "projects": []})
    with pytest.raises(EmbeddingNotConfigured):
        await world.gateway().embed(ALICE, ["内容"])
