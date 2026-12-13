import re
from pathlib import Path

from httpx2 import ASGITransport, AsyncClient

from mantle.core.settings import Settings
from mantle.gateway.app import create_app


async def test_optional_web_build_serves_app_routes_and_keeps_api_errors(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<title>Mantle fixture</title>", encoding="utf-8")
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "index-abcdefgh.js").write_text("export {}", encoding="utf-8")
    app = create_app(Settings(features=frozenset({"m1"}), web_dir=tmp_path))

    @app.post("/fixture/protected")
    async def protected() -> dict[str, bool]:
        return {"available": True}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        for path in ("/", "/login", "/devices/01937fc9-2900-7000-8000-000000000001", "/admin"):
            page = await client.get(path)
            assert page.status_code == 200 and "<title>Mantle fixture</title>" in page.text
            assert page.headers["Cache-Control"] == "no-store"
            assert "default-src 'self'" in page.headers["Content-Security-Policy"]
        asset = await client.get("/assets/index-abcdefgh.js")
        assert asset.status_code == 200 and "immutable" in asset.headers["Cache-Control"]
        assert (await client.get("/v1/health")).json()["status"] == "ok"
        assert (await client.get("/v1/features")).json() == {"workspace": False}
        assert (await client.get("/tasks")).status_code == 404
        assert (await client.get("/v1/missing")).status_code == 404
        assert (await client.get("/assets/missing.js")).status_code == 404
        protected_response = await client.post("/fixture/protected")
        assert protected_response.json() == {"available": True}


async def test_workspace_deep_links_are_served_only_with_m2_enabled(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text(
        "<head><title>Mantle workspace</title></head>", encoding="utf-8"
    )
    features = frozenset({"m1", "m2"})
    app = create_app(Settings(features=features, web_dir=tmp_path))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        assert (await client.get("/v1/features")).json() == {"workspace": True}
        assert (await client.get("/memory")).status_code == 404
        for path in (
            "/workspace",
            "/p/tasks",
            "/v1/layouts",
            "/library",
            "/inbox",
            "/actions",
            "/v1/library",
            "/v1/uploads",
            "/files/01937fc9-2900-7000-8000-000000000001",
        ):
            assert (await client.get(path)).status_code == 404
        assert (await client.get("/imports")).status_code == 404
        entity = "01937fc9-2900-7000-8000-000000000001"
        for path in (
            f"/c/{entity}",
            "/tasks",
            "/bots/new",
            f"/bots/{entity}/settings",
            "/settings/providers",
            "/settings/models",
            "/usage",
            "/experiments",
            f"/experiments/{entity}",
            f"/experiments/compare/{entity}",
        ):
            page = await client.get(path)
            assert page.status_code == 200
            assert page.headers["Cache-Control"] == "no-store"
            assert "Mantle workspace" in page.text
        assert (await client.get("/c/invalid")).status_code == 404
        first = await client.get("/tasks")
        second = await client.get("/tasks")
        policies = [
            first.headers["Content-Security-Policy"],
            second.headers["Content-Security-Policy"],
        ]
        assert policies[0] != policies[1]
        for response, policy in zip((first, second), policies, strict=True):
            nonce = re.search(r"style-src 'self' 'nonce-([\w-]+)'", policy)
            assert nonce is not None
            assert f'<meta name="mantle-style-nonce" nonce="{nonce[1]}">' in response.text
            assert "'unsafe-inline'" not in policy


async def test_memory_deep_link_requires_m3(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<head></head>", encoding="utf-8")
    app = create_app(Settings(features=frozenset({"m1", "m2", "m3"}), web_dir=tmp_path))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        assert (await client.get("/v1/features")).json() == {"workspace": True, "memory": True}
        assert (await client.get("/memory")).status_code == 200
        assert (await client.get("/memory/review")).status_code == 200
        assert (await client.get("/imports")).status_code == 200
        assert (await client.get("/imports/123")).status_code == 200


async def test_layout_deep_links_without_memory(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<head></head>", encoding="utf-8")
    app = create_app(Settings(features=frozenset({"m1", "m2", "m4"}), web_dir=tmp_path))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        assert (await client.get("/v1/features")).json() == {"workspace": True, "layouts": True}
        for path in (
            "/workspace",
            "/p/tasks",
            "/p/chat%3A123",
            "/library",
            "/inbox",
            "/actions",
            "/files/01937fc9-2900-7000-8000-000000000001",
        ):
            assert (await client.get(path)).status_code == 200
        assert (await client.get("/p/tasks/extra")).status_code == 404
        assert (await client.get("/memory")).status_code == 404


async def test_office_uses_exact_frame_and_form_origins_only_when_configured(
    tmp_path: Path,
) -> None:
    (tmp_path / "index.html").write_text("<head><title>Office</title></head>", encoding="utf8")
    editor = "https://editor.example.test"
    for configured in (None, editor):
        app = create_app(
            Settings(
                features=frozenset({"m1", "m2", "m4"}),
                web_dir=tmp_path,
                public_url="https://app.example.test",
                office_url=configured,
            )
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            page = await client.get("/library")
            policy = page.headers["Content-Security-Policy"].split("; ")
            assert page.headers["Referrer-Policy"] == "no-referrer"
            assert "frame-ancestors 'none'" in policy and "default-src 'self'" in policy
            assert any(row.startswith("style-src 'self' 'nonce-") for row in policy)
            assert (f"frame-src 'self' {editor}" in policy) == bool(configured)
            assert (f"form-action 'self' {editor}" in policy) == bool(configured)
            if configured is None:
                denied = await client.get("/wopi/files/01937fc9-2900-7000-8000-000000000001")
                assert denied.status_code == 404


async def test_pwa_serves_only_the_m4_install_files_from_the_build_root(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<head></head>", encoding="utf-8")
    files = {
        "manifest.webmanifest": "application/manifest+json",
        "mantle.svg": "image/svg+xml",
        "mantle-192.png": "image/png",
        "mantle-512.png": "image/png",
        "sw.js": "text/javascript",
    }
    for name in [*files, "other.js", "sw.js.map"]:
        (tmp_path / name).write_bytes(b"fixture")
    for enabled in (False, True):
        features = {"m1", "m2", "m4"} if enabled else {"m1", "m2"}
        app = create_app(Settings(features=frozenset(features), web_dir=tmp_path))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            for name, mime in files.items():
                response = await client.get("/" + name)
                if not enabled:
                    assert response.status_code == 404
                    continue
                assert response.status_code == 200
                assert response.content == b"fixture"
                assert response.headers["content-type"].split(";")[0] == mime
                assert response.headers["cache-control"] == "no-cache"
                assert response.headers["x-content-type-options"] == "nosniff"
                head = await client.head("/" + name)
                assert head.status_code == 200 and not head.content
                assert "/" + name not in app.openapi()["paths"]
            for path in ("/other.js", "/sw.js.map", "/sw.js/extra", "/v1/missing"):
                assert (await client.get(path)).status_code == 404
            if enabled:
                (tmp_path / "sw.js").unlink()
                assert (await client.get("/sw.js")).status_code == 404
