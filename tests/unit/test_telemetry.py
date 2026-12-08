import json
import logging

from httpx2 import ASGITransport, AsyncClient
from prometheus_client import generate_latest

from mantle.core import context
from mantle.gateway.app import create_app
from mantle.gateway.fakes import FakeReadiness
from mantle.gateway.telemetry import JsonLogFormatter, Metrics, RequestLogFilter


def test_structured_logging_drops_credential_values_and_exception_details() -> None:
    sensitive = {
        "password": "test-password",
        "otp": "test-otp-value",
        "cookie": "test-cookie",
        "authorization": "Bearer test-session",
        "secret": "test-private-key",
        "code": "test-code",
    }
    try:
        raise RuntimeError("raw exception credential")
    except RuntimeError as error:
        record = logging.LogRecord(
            "mantle.gateway",
            logging.ERROR,
            __file__,
            1,
            "Checking %s %s",
            (sensitive, "mtl_pat_test_raw"),
            (type(error), error, error.__traceback__),
        )
    request = context.request_id.set("test-request")
    user = context.user_id.set("test-user")
    try:
        assert RequestLogFilter().filter(record)
        result = JsonLogFormatter().format(record)
    finally:
        context.user_id.reset(user)
        context.request_id.reset(request)
    fields = json.loads(result)
    assert fields["request_id"] == "test-request"
    assert fields["user_id"] == "test-user"
    assert fields["device_id"] is None
    assert fields["level"] == "ERROR"
    assert "raw exception credential" not in result
    assert "mtl_pat_test_raw" not in result
    assert all(value not in result for value in sensitive.values())


def test_unquoted_credentials_redact_punctuation_and_prefixed_keys() -> None:
    record = logging.LogRecord(
        "mantle.gateway",
        logging.INFO,
        __file__,
        1,
        "new_password=test-random,its-continuation\notp_code=654321",
        (),
        None,
    )
    assert RequestLogFilter().filter(record)
    result = JsonLogFormatter().format(record)
    assert "test-random" not in result
    assert "its-continuation" not in result
    assert "654321" not in result


async def test_metrics_use_route_templates_and_exclude_raw_paths() -> None:
    metrics = Metrics()
    app = create_app(readiness=FakeReadiness(), metrics=metrics)

    @app.get("/items/{item_id}")
    async def item(item_id: str) -> dict[str, str]:
        return {"id": item_id}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://mantle") as client:
        assert (await client.get("/items/private-id")).status_code == 200
        assert (await client.get("/items/other-id")).status_code == 200
        assert (await client.get("/missing/private-id")).status_code == 404
        assert (await client.get("/metrics")).status_code == 404

    output = generate_latest(metrics.registry).decode()
    assert (
        'mantle_http_requests_total{method="GET",route="/items/{item_id}",status="200"} 2.0'
        in output
    )
    assert "private-id" not in output
    assert "other-id" not in output
    assert 'mantle_database_pool_connections{state="idle"} 0.0' in output
