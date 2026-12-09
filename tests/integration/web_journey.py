"""Run explicitly after building clients/web and installing the Playwright browser."""

import asyncio
import os
from base64 import b32decode, b64encode
from contextlib import AsyncExitStack
from pathlib import Path
from uuid import UUID

import pytest
import uvicorn
from conftest import DatabaseUrls
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding
from fastapi import HTTPException
from httpx2 import ASGITransport, AsyncClient
from pydantic import BaseModel, Field, SecretStr
from test_device_links import _loopback_socket
from websockets.asyncio.client import connect

from mantle.auth.mail import MailMessage
from mantle.auth.second_factor import totp_code
from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.gateway.app import create_app
from mantle.substrate.auth_protocol import TOTP_INTERVAL
from sim.device import SimulatedPeer

WEB = Path(__file__).resolve().parents[2] / "clients" / "web"


class FixtureMailer:
    def __init__(self) -> None:
        self.messages: list[MailMessage] = []

    async def send(self, message: MailMessage) -> None:
        self.messages.append(message)


class FixtureSeed(BaseModel):
    seed: str = Field(pattern=r"^[A-Z2-7]{32}$")


class FixtureDevice(BaseModel):
    token: str


@pytest.mark.integration
async def test_browser_journey(
    migrated_database: DatabaseUrls, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail = FixtureMailer()
    monkeypatch.setattr("mantle.gateway.app.configure_mailer", lambda _settings: mail)
    secret_dir = tmp_path / "secrets"
    clock = SystemClock()
    init_secrets(secret_dir)
    init_device_ca(secret_dir, clock)
    with _loopback_socket() as listener:
        port = listener.getsockname()[1]
        origin = f"http://localhost:{port}"
        app = create_app(
            Settings(
                database_url=SecretStr(migrated_database.app),
                secrets_dir=secret_dir,
                storage_path=tmp_path,
                web_dir=WEB / "dist",
                features=frozenset({"m1"}),
                public_url=origin,
                device_endpoint=f"wss://localhost:{port}/device/v4",
                device_auth="challenge",
                password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
            )
        )

        @app.get("/fixture/mail", include_in_schema=False)
        async def delivered(address: str, subject: str) -> dict[str, str]:
            for message in reversed(mail.messages):
                if message.recipient == address and message.subject == subject:
                    return {"text": message.text}
            raise HTTPException(status_code=404)

        @app.post("/fixture/totp", include_in_schema=False)
        async def code(body: FixtureSeed) -> dict[str, str]:
            step = int(clock.now().timestamp()) // TOTP_INTERVAL
            return {"code": totp_code(b32decode(body.seed), step)}

        async with AsyncExitStack() as peers:

            @app.post("/fixture/device", status_code=201, include_in_schema=False)
            async def enroll(body: FixtureDevice) -> dict[str, str]:
                key = Ed25519PrivateKey.generate()
                csr = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([]))
                transport = ASGITransport(app=app, client=("127.0.0.1", 12_345))
                async with AsyncClient(transport=transport, base_url=origin) as client:
                    result = await client.post(
                        "/v1/devices/enroll",
                        headers={"Idempotency-Key": "browser-test-device-enrollment"},
                        json={
                            "token": body.token,
                            "public_key": b64encode(key.public_key().public_bytes_raw()).decode(),
                            "csr": csr.sign(key, None).public_bytes(Encoding.PEM).decode(),
                            "inventory": {"system": {"family": "linux", "architecture": "x86_64"}},
                            "excluded": ["network"],
                            "client_version": "0.1.0-sim",
                            "protocol_versions": [4],
                        },
                    )
                if result.status_code != 201:
                    raise HTTPException(status_code=result.status_code)
                device_id = UUID(result.json()["device_id"])
                socket = await peers.enter_async_context(
                    connect(f"ws://127.0.0.1:{port}/device/v4", proxy=None, ping_interval=None)
                )
                peer = SimulatedPeer(socket)
                peers.push_async_callback(peer.close)
                async with asyncio.timeout(10):
                    await peer.start(device_id, key)
                    await peer.heartbeat()
                return {"device_id": str(device_id)}

            server = uvicorn.Server(
                uvicorn.Config(app, ws="websockets-sansio", log_config=None, access_log=False)
            )
            task = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(15):
                    while not server.started:
                        if task.done():
                            await task
                            pytest.fail("Browser fixture could not start")
                        await asyncio.sleep(0.05)
                process = await asyncio.create_subprocess_exec(
                    "node",
                    "node_modules/@playwright/test/cli.js",
                    "test",
                    "--project=journey",
                    cwd=WEB,
                    env={**os.environ, "MANTLE_WEB_E2E_URL": origin},
                )
                try:
                    assert await asyncio.wait_for(process.wait(), timeout=90) == 0
                finally:
                    if process.returncode is None:
                        process.terminate()
                        await process.wait()
            finally:
                await peers.aclose()
                server.should_exit = True
                await asyncio.wait_for(task, timeout=15)
