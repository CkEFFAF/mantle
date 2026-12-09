"""Serve the optional first-party Web build from the gateway origin."""

import re
from pathlib import Path

from fastapi import FastAPI, Request
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

_APP_PATHS = (
    "/",
    "/signup",
    "/setup",
    "/login",
    "/verify",
    "/verify-email",
    "/reset",
    "/password-reset",
    "/settings/security",
    "/devices",
    "/devices/enroll",
    "/devices/share",
    "/devices/{device_id:uuid}",
    "/admin",
)
_BUILD_ASSET = re.compile(r"[^/]+-[A-Za-z0-9_-]{8,}\.[a-zA-Z0-9]+")
_CSP = "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"


class BuildAssets(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if _BUILD_ASSET.fullmatch(Path(path).as_posix()):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def install_web(app: FastAPI, configured: Path | None) -> None:
    directory = configured if configured is not None else Path("clients/web/dist")
    if not (directory / "index.html").is_file():
        if configured is not None:
            raise ValueError("MANTLE_WEB_DIR does not contain a built index.html")
        return
    build = StaticFiles(directory=directory)

    async def shell(request: Request) -> Response:
        response = await build.get_response("index.html", request.scope)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = _CSP
        return response

    for path in _APP_PATHS:
        app.add_api_route(path, shell, methods=["GET", "HEAD"], include_in_schema=False)
    assets = directory / "assets"
    if assets.is_dir():
        app.mount("/assets", BuildAssets(directory=assets), name="web-assets")
