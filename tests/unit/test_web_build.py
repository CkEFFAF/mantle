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
        assert (await client.get("/v1/missing")).status_code == 404
        assert (await client.get("/assets/missing.js")).status_code == 404
        assert (await client.post("/fixture/protected")).json() == {"available": True}
