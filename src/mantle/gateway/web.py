"""Serve the optional first-party Web build from the gateway origin."""

import re
from pathlib import Path

from fastapi import FastAPI
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

_APP_PATHS = frozenset(
    {
        "",
        ".",
        "signup",
        "setup",
        "login",
        "verify",
        "verify-email",
        "reset",
        "password-reset",
        "email-change",
        "settings/security",
        "devices",
        "devices/enroll",
        "devices/share",
        "admin",
    }
)
_DEVICE = re.compile(r"devices/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_BUILD_ASSET = re.compile(r"assets/[^/]+-[A-Za-z0-9_-]{8,}\.[a-zA-Z0-9]+")
_CSP = "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"


class WebBuild(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        normalized = Path(path).as_posix().rstrip("/")
        if normalized in _APP_PATHS or _DEVICE.fullmatch(normalized):
            response = await super().get_response("index.html", scope)
            response.headers["Cache-Control"] = "no-store"
            response.headers["Content-Security-Policy"] = _CSP
            return response
        if not normalized.startswith("assets/"):
            raise HTTPException(status_code=404)
        response = await super().get_response(path, scope)
        if _BUILD_ASSET.fullmatch(normalized):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def install_web(app: FastAPI, configured: Path | None) -> None:
    directory = configured if configured is not None else Path("clients/web/dist")
    if (directory / "index.html").is_file():
        app.mount("/", WebBuild(directory=directory), name="web")
    elif configured is not None:
        raise ValueError("MANTLE_WEB_DIR does not contain a built index.html")
