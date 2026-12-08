from pathlib import Path
from uuid import UUID

from fastapi import Request, WebSocket
from fastapi.testclient import TestClient

from mantle.core.settings import Settings
from mantle.gateway.app import create_app
from mantle.gateway.fakes import FakeReadiness
from mantle.gateway.readiness import DependencyReadiness


def test_health_readiness_and_openapi() -> None:
    with TestClient(create_app(readiness=FakeReadiness())) as client:
        for endpoint in ("health", "ready"):
            response = client.get(f"/v1/{endpoint}")
            assert response.status_code == 200
            assert response.json() == {"status": "ok"}
            assert UUID(response.headers["X-Request-ID"]).version == 7
        paths = client.get("/v1/openapi.json").json()["paths"]
        assert set(paths) == {"/v1/health", "/v1/ready"}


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
