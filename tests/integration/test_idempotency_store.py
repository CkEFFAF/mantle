"""Exercise identical key semantics with in-memory and PostgreSQL storage."""

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from conftest import ALICE, ALICE_ROOT, BOB, DatabaseUrls

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.gateway.idempotency import WriteResponse, execute_idempotently
from mantle.substrate.database import Database, DatabaseUnitOfWork
from mantle.substrate.idempotency import PostgresIdempotencyStore
from mantle.substrate.idempotency_fakes import InMemoryIdempotencyStore
from mantle.substrate.idempotency_protocol import IdempotencyScope, IdempotencyStore
from mantle.substrate.protocol import UnitOfWork

_ALICE = IdempotencyScope(TenantContext(ALICE))
_BOB = IdempotencyScope(TenantContext(BOB))
_HASHES = (b"r" * 32,)


@pytest.fixture
async def idempotency_database(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    database = await Database.open(migrated_database.app, max_size=4)
    try:
        yield database
    finally:
        await database.close()


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def idempotency_store(request: pytest.FixtureRequest) -> IdempotencyStore:
    if request.param == "postgres":
        return PostgresIdempotencyStore(request.getfixturevalue("idempotency_database"))
    return InMemoryIdempotencyStore()


async def test_replay_is_scoped_and_writes_once(idempotency_store: IdempotencyStore) -> None:
    calls = 0
    clock = FakeClock()

    async def operation(_work: UnitOfWork | None) -> WriteResponse:
        nonlocal calls
        calls += 1
        return WriteResponse(201, {"count": calls})

    async def execute(
        scope: IdempotencyScope, hashes: tuple[bytes, ...] = _HASHES
    ) -> WriteResponse:
        return await execute_idempotently(
            idempotency_store,
            scope,
            "scoped-replay",
            hashes,
            clock,
            operation,
            request_id="current",
        )

    assert (await execute(_ALICE)).body == {"count": 1}
    replay = await execute(_ALICE, (b"n" * 32, *_HASHES))
    assert replay.body == {"count": 1}
    assert replay.headers == {"Idempotent-Replayed": "true"}
    with pytest.raises(MantleError) as error:
        await execute(_ALICE, (b"different" + b"x" * 23,))
    assert (error.value.code, error.value.status_code) == (ErrorCode.IDEMPOTENCY_MISMATCH, 422)
    assert (await execute(_BOB)).body == {"count": 2}


async def test_concurrent_same_key_is_in_progress(idempotency_store: IdempotencyStore) -> None:
    started = asyncio.Event()
    finish = asyncio.Event()
    clock = FakeClock()

    async def operation(_work: UnitOfWork | None) -> WriteResponse:
        started.set()
        await finish.wait()
        return WriteResponse(200, {"ok": True})

    async def execute() -> WriteResponse:
        return await execute_idempotently(
            idempotency_store, _ALICE, "concurrent", _HASHES, clock, operation, request_id="current"
        )

    first = asyncio.create_task(execute())
    try:
        await asyncio.wait_for(started.wait(), 5)
        with pytest.raises(MantleError) as error:
            await asyncio.wait_for(execute(), 5)
        assert (error.value.code, error.value.status_code) == (
            ErrorCode.IDEMPOTENCY_IN_PROGRESS,
            409,
        )
    finally:
        finish.set()
        await first
    assert (await execute()).headers["Idempotent-Replayed"] == "true"


async def test_expired_keys_and_5xx_are_retryable(idempotency_store: IdempotencyStore) -> None:
    clock = FakeClock()
    calls = 0

    async def operation(_work: UnitOfWork | None) -> WriteResponse:
        nonlocal calls
        calls += 1
        return WriteResponse(503 if calls == 1 else 201, {"attempt": calls})

    async def execute() -> WriteResponse:
        return await execute_idempotently(
            idempotency_store, _ALICE, "expiry", _HASHES, clock, operation, request_id="current"
        )

    assert (await execute()).status == 503
    assert (await execute()).body == {"attempt": 2}
    assert (await execute()).body == {"attempt": 2}
    clock.advance(timedelta(hours=24))
    assert (await execute()).body == {"attempt": 3}


async def test_denial_cached_with_current_request_id(idempotency_store: IdempotencyStore) -> None:
    calls = 0
    clock = FakeClock()

    async def denied(_work: UnitOfWork | None) -> WriteResponse:
        nonlocal calls
        calls += 1
        raise MantleError(ErrorCode.FORBIDDEN, "Denied", status_code=403)

    for request_id in ("original", "replayed"):
        result = await execute_idempotently(
            idempotency_store, _ALICE, "error-replay", _HASHES, clock, denied, request_id=request_id
        )
        assert result.status == 403
        assert result.body == {
            "error": {
                "code": "forbidden",
                "message": "Denied",
                "details": {},
                "request_id": request_id,
            }
        }
    assert calls == 1


async def test_replay_never_returns_one_time_secrets(idempotency_store: IdempotencyStore) -> None:
    payload = {
        "access_token": "value-created-once",
        "link": "https://example.test/?grant=123",
        "id": "reference",
    }
    clock = FakeClock()
    scope = IdempotencyScope(None, "a" * 64)

    async def operation(_work: UnitOfWork | None) -> WriteResponse:
        return WriteResponse(201, payload, {"Set-Cookie": "one-time=1"})

    async def execute() -> WriteResponse:
        return await execute_idempotently(
            idempotency_store,
            scope,
            "one-time",
            _HASHES,
            clock,
            operation,
            request_id="current",
            secret_fields={"link"},
        )

    assert (await execute()).body == payload
    replay = await execute()
    assert replay.body == {
        "access_token": None,
        "link": None,
        "id": "reference",
        "secret_shown": True,
    }
    assert replay.headers == {"Idempotent-Replayed": "true"}


@pytest.mark.integration
async def test_business_rollback_and_result_commit_share_database_transaction(
    idempotency_database: Database,
) -> None:
    database = idempotency_database
    clock = FakeClock()
    store = PostgresIdempotencyStore(database)

    async def operate(status: int, value: str, key: str) -> WriteResponse:
        async def write(work: UnitOfWork | None) -> WriteResponse:
            assert isinstance(work, DatabaseUnitOfWork)
            connection = work.connection_for(database, _ALICE.tenant)
            await connection.execute(
                "UPDATE public.scopes SET title = $1 WHERE id = $2", value, ALICE_ROOT
            )
            return WriteResponse(status, {"title": value})

        return await execute_idempotently(
            store, _ALICE, key, _HASHES, clock, write, request_id="current"
        )

    async def title() -> str | None:
        async with database.tenant_transaction(_ALICE.tenant) as connection:
            return await connection.fetchval(
                "SELECT title FROM public.scopes WHERE id = $1", ALICE_ROOT
            )

    original = await title()
    assert (await operate(422, "failed-4xx", "savepoint-rejected")).status == 422
    assert await title() == original
    assert (await operate(503, "failed-5xx", "savepoint-retry")).status == 503
    assert await title() == original
    assert (await operate(200, "committed", "savepoint-retry")).status == 200
    try:
        assert await title() == "committed"
        assert (await operate(200, "must-not-overwrite", "savepoint-retry")).body == {
            "title": "committed"
        }
        assert await title() == "committed"
    finally:
        async with database.tenant_transaction(_ALICE.tenant) as connection:
            await connection.execute(
                "UPDATE public.scopes SET title = $1 WHERE id = $2", original, ALICE_ROOT
            )
