import json

import pytest
from fastapi.testclient import TestClient
from mantle_protocol import (
    HelloFrame,
    HelloPayload,
    PingFrame,
    PongFrame,
    TimestampPayload,
    WelcomeFrame,
    decode_frame,
    encode_frame,
)
from starlette.websockets import WebSocketDisconnect

from sim.device import app as device_app
from sim.provider import app as provider_app


def test_device_session_acknowledges_connect_inventory_and_heartbeat() -> None:
    client = TestClient(device_app)
    frames = (
        {"type": "connect", "version": 4, "device_id": "sim-laptop"},
        {"type": "inventory", "os": "windows", "capabilities": ["file.read"]},
        {"type": "heartbeat"},
    )
    with client.websocket_connect("/device/v4") as socket:
        for frame in frames:
            socket.send_json(frame)
            assert socket.receive_json() == {
                "type": "ack",
                "event": frame["type"],
                "device_id": "sim-laptop",
            }


def test_reference_device_uses_v4_binary_frames() -> None:
    with TestClient(device_app).websocket_connect("/device/v4") as socket:
        hello = HelloFrame(
            id=1,
            p=HelloPayload(
                versions=[4],
                features=[],
                client_version="0.1.0",
                device_id="01937fc9-2900-7000-8000-000000000001",
            ),
        )
        socket.send_bytes(encode_frame(hello))
        welcome = decode_frame(socket.receive_bytes())
        assert isinstance(welcome, WelcomeFrame) and welcome.re == hello.id
        socket.send_bytes(encode_frame(PingFrame(id=2, p=TimestampPayload(ts=99))))
        pong = decode_frame(socket.receive_bytes())
        assert isinstance(pong, PongFrame) and pong.re == 2 and pong.p.ts == 99


@pytest.mark.parametrize(
    "first_message",
    [
        '{"type":"connect","version":3,"device_id":"wrong-version"}',
        '{"type":"connect","device_id":"missing-version"}',
        '{"type":"heartbeat"}',
        "not-json",
    ],
)
def test_device_session_rejects_an_invalid_handshake(first_message: str) -> None:
    client = TestClient(device_app)
    with client.websocket_connect("/device/v4") as socket:
        socket.send_text(first_message)
        with pytest.raises(WebSocketDisconnect) as caught:
            socket.receive_json()
    assert caught.value.code == 1008


def test_provider_serves_chat_and_usage_without_external_calls() -> None:
    client = TestClient(provider_app)
    request = {
        "model": "test-model",
        "messages": [{"role": "user", "content": "A test message"}],
        "response_format": {"type": "json_object"},
    }
    response = client.post("/v1/chat/completions", json=request)
    assert response.status_code == 200
    assert response.headers["x-ratelimit-remaining-requests"] == "99"
    body = response.json()
    assert body["model"] == request["model"]
    assert body["usage"]["prompt_tokens"] == 3
    assert body["usage"]["total_tokens"] > 3
    assert json.loads(body["choices"][0]["message"]["content"])["result"]
    assert client.post("/inference/go/v1/chat/completions", json=request).json() == body

    usage_response = client.get("/v1/organization/usage/completions")
    assert usage_response.status_code == 200
    assert usage_response.json()["data"][0]["results"][0]["num_model_requests"] > 0


def test_provider_supplies_deepseek_balance_and_opencode_go_windows() -> None:
    client = TestClient(provider_app)
    balance = client.get("/user/balance")
    assert balance.status_code == 200
    assert balance.json()["is_available"] is True
    assert balance.json()["balance_infos"][0]["currency"] == "CNY"

    usage = client.get("/inference/go/v1/usage")
    assert usage.status_code == 200
    windows = usage.json()["usage"]
    assert set(windows) == {"rolling", "weekly", "monthly"}
    assert windows["weekly"]["percent"] == 100
    assert windows["weekly"]["status"] == "rate-limited"
