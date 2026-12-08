import asyncio
import smtplib
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID

import pytest
from fastapi import Request, WebSocket
from fastapi.testclient import TestClient

from mantle.auth.mail import SmtpMailer
from mantle.core.secrets import init_secrets
from mantle.core.settings import Settings
from mantle.gateway.app import create_app
from mantle.gateway.fakes import FakeReadiness
from mantle.gateway.readiness import DatabaseProvider, DependencyReadiness
from mantle.substrate.database import Database


@pytest.fixture(autouse=True)
def configured_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    secrets_dir = tmp_path / "secrets"
    init_secrets(secrets_dir)
    monkeypatch.setenv("MANTLE_SECRETS_DIR", str(secrets_dir))


def test_health_readiness_and_openapi() -> None:
    with TestClient(create_app(readiness=FakeReadiness())) as client:
        for endpoint in ("health", "ready"):
            response = client.get(f"/v1/{endpoint}")
            assert response.status_code == 200
            assert response.json() == {"status": "ok"}
            assert UUID(response.headers["X-Request-ID"]).version == 7
        paths = client.get("/v1/openapi.json").json()["paths"]
        assert set(paths) == {"/v1/health", "/v1/ready"}


def test_optional_mailer_is_configured_without_connecting_at_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    smtp = Mock(side_effect=AssertionError("startup must not connect to SMTP"))
    monkeypatch.setattr(smtplib, "SMTP", smtp)
    disabled = create_app(Settings(database_url=None), readiness=FakeReadiness())
    with TestClient(disabled):
        assert disabled.state.mailer is None
    enabled = create_app(
        Settings(
            database_url=None,
            smtp_host="mailpit",
            smtp_from="mantle@example.test",
            smtp_security="plain",
        ),
        readiness=FakeReadiness(),
    )
    with TestClient(enabled):
        assert isinstance(enabled.state.mailer, SmtpMailer)
    smtp.assert_not_called()


def test_real_readiness_reports_missing_dependencies(tmp_path: Path) -> None:
    settings = Settings(database_url=None, storage_path=tmp_path / "missing")
    with TestClient(create_app(settings)) as client:
        response = client.get("/v1/ready")
        assert response.status_code == 503
        assert response.json()["error"] == {
            "code": "service_unavailable",
            "message": "A required dependency is unavailable",
            "details": {"dependencies": ["database", "storage"]},
            "request_id": response.headers["X-Request-ID"],
        }
        settings.storage_path.mkdir()
        second_response = client.get("/v1/ready")
        assert second_response.json()["error"]["details"] == {"dependencies": ["database"]}


def test_unrouted_errors_carry_the_same_envelope_and_preserve_allow() -> None:
    with TestClient(create_app(readiness=FakeReadiness())) as client:
        missing = client.get("/v1/missing")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "not_found"
        assert missing.json()["error"]["request_id"] == missing.headers["X-Request-ID"]
        wrong_method = client.post("/v1/health")
        assert wrong_method.status_code == 405
        assert wrong_method.headers["Allow"] == "GET"
        assert wrong_method.json()["error"]["code"] == "method_not_allowed"


def test_mutating_request_passes_idempotency_key_to_route_context() -> None:
    app = create_app(readiness=FakeReadiness())

    @app.post("/test-mutation")
    def test_mutation(request: Request) -> dict[str, str]:
        return {"key": request.state.idempotency_key}

    with TestClient(app) as client:
        response = client.post("/test-mutation", headers={"Idempotency-Key": "request-1"})
        assert response.json() == {"key": "request-1"}


def test_unexpected_failure_does_not_return_raw_exception_text() -> None:
    app = create_app(readiness=FakeReadiness())

    @app.get("/test-error")
    def test_error() -> None:
        raise RuntimeError("private database details")

    with TestClient(app) as client:
        response = client.get("/test-error")
        assert response.status_code == 500
        assert response.json()["error"]["code"] == "internal_error"
        assert "private database details" not in response.text


class _StaleDatabase:
    async def schema_ready(self) -> bool:
        return False


class _StaleDatabases:
    async def get(self) -> _StaleDatabase:
        return _StaleDatabase()


def test_readiness_reports_a_database_behind_the_expected_migration(tmp_path: Path) -> None:
    settings = Settings(database_url=None, storage_path=tmp_path)
    probe = DependencyReadiness(settings, _StaleDatabases())  # type: ignore[arg-type]
    with TestClient(create_app(settings, readiness=probe)) as client:
        response = client.get("/v1/ready")
        assert response.status_code == 503
        assert response.json()["error"]["details"] == {"dependencies": ["migrations"]}


def test_request_id_is_set_for_websocket_connections() -> None:
    app = create_app(readiness=FakeReadiness())

    @app.websocket("/test-socket")
    async def socket(websocket: WebSocket) -> None:
        await websocket.accept()
        await websocket.send_text(websocket.state.request_id)
        await websocket.close()

    with TestClient(app) as client, client.websocket_connect("/test-socket") as connection:
        assert UUID(connection.receive_text()).version == 7


class _ProbeDatabase:
    def __init__(self) -> None:
        self.connected = True
        self.queries = 0
        self.closed = False

    async def schema_ready(self) -> bool:
        self.queries += 1
        if not self.connected:
            await asyncio.Event().wait()
        return True

    async def close(self) -> None:
        self.closed = True


@pytest.fixture
def clock() -> list[float]:
    return [0.0]


async def test_connection_attempt_is_single_flight_and_retries_with_backoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clock: list[float]
) -> None:
    attempts = 0
    unblock = asyncio.Event()
    database = _ProbeDatabase()

    async def open_pool(*_args: object, **_kwargs: object) -> _ProbeDatabase:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            await unblock.wait()
            raise OSError("database offline")
        if attempts == 2:
            raise OSError("still offline")
        return database

    monkeypatch.setattr(Database, "open", open_pool)
    monkeypatch.setenv("MANTLE_DATABASE_URL", "postgresql://mantle_app@127.0.0.1/mantle")
    settings = Settings(storage_path=tmp_path)
    provider = DatabaseProvider(settings, now=lambda: clock[0])
    probe = DependencyReadiness(settings, provider, now=lambda: clock[0])

    try:
        results = await asyncio.wait_for(
            asyncio.gather(*(probe.unavailable() for _ in range(12))), timeout=1.5
        )
        assert results == [("database",)] * 12
        assert attempts == 1
        unblock.set()
        await asyncio.sleep(0)
        assert await probe.unavailable() == ("database",)
        assert attempts == 1
        clock[0] = 1
        assert await probe.unavailable() == ("database",)
        assert attempts == 2
        clock[0] = 2
        assert await probe.unavailable() == ("database",)
        assert attempts == 2
        clock[0] = 3
        assert await probe.unavailable() == ("database",)
        assert await probe.unavailable() == ()
        assert attempts == 3
    finally:
        await provider.close()
    assert database.closed


async def test_ready_times_out_when_an_existing_pool_stops_responding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clock: list[float]
) -> None:
    database = _ProbeDatabase()

    async def open_pool(*_args: object, **_kwargs: object) -> _ProbeDatabase:
        return database

    monkeypatch.setattr(Database, "open", open_pool)
    monkeypatch.setenv("MANTLE_DATABASE_URL", "postgresql://mantle_app@127.0.0.1/mantle")
    settings = Settings(storage_path=tmp_path)
    provider = DatabaseProvider(settings, now=lambda: clock[0])
    probe = DependencyReadiness(settings, provider, now=lambda: clock[0])
    try:
        await probe.unavailable()
        assert await probe.unavailable() == ()
        database.connected = False
        assert await asyncio.wait_for(probe.unavailable(), timeout=1.5) == ("database",)
        assert await probe.unavailable() == ("database",)
        assert database.queries == 2
        clock[0] = 1
        database.connected = True
        assert await probe.unavailable() == ()
    finally:
        await provider.close()
