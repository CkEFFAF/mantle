"""Serve the optional first-party Web build from the gateway origin."""

import re
from pathlib import Path
from secrets import token_urlsafe

from fastapi import FastAPI, HTTPException
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, HTMLResponse, Response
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
_WORKSPACE_PATHS = (
    "/c/{conversation_id:uuid}",
    "/tasks",
    "/bots/new",
    "/bots/{bot_id:uuid}/settings",
    "/settings/providers",
    "/settings/models",
    "/usage",
    "/experiments",
    "/experiments/compare/{ids}",
    "/experiments/{experiment_id:uuid}",
)
_BUILD_ASSET = re.compile(r"[^/]+-[A-Za-z0-9_-]{8,}\.[a-zA-Z0-9]+")
_CSP = "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"

_PWA_FILES = {
    "manifest.webmanifest": "application/manifest+json",
    "mantle.svg": "image/svg+xml",
    "mantle-192.png": "image/png",
    "mantle-512.png": "image/png",
    "sw.js": "text/javascript",
}


def _install_pwa(app: FastAPI, directory: Path) -> None:
    def register(name: str, media_type: str) -> None:
        async def serve() -> Response:
            file = (directory / name).resolve()
            if not file.is_relative_to(directory) or not file.is_file():
                raise HTTPException(status_code=404)
            return FileResponse(
                file,
                media_type=media_type,
                headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"},
            )

        app.add_api_route(f"/{name}", serve, methods=["GET", "HEAD"], include_in_schema=False)

    for name, media_type in _PWA_FILES.items():
        register(name, media_type)


class BuildAssets(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if _BUILD_ASSET.fullmatch(Path(path).as_posix()):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def install_web(
    app: FastAPI,
    configured: Path | None,
    *,
    workspace: bool = False,
    memory: bool = False,
    layouts: bool = False,
    approvals: bool = False,
    network: bool = False,
    office_url: str | None = None,
) -> None:
    directory = (configured if configured is not None else Path("clients/web/dist")).resolve()
    index = (directory / "index.html").resolve()
    if not index.is_relative_to(directory) or not index.is_file():
        if configured is not None:
            raise ValueError("MANTLE_WEB_DIR does not contain a built index.html")
        return

    csp = _CSP
    if office_url:
        csp += f"; frame-src 'self' {office_url}; form-action 'self' {office_url}"

    async def shell() -> Response:
        try:
            html = await run_in_threadpool(index.read_text, encoding="utf-8")
        except FileNotFoundError:
            raise HTTPException(status_code=404) from None
        nonce = token_urlsafe(24)
        tag = f'<meta name="mantle-style-nonce" nonce="{nonce}">'
        return HTMLResponse(
            html.replace("</head>", f"{tag}\n</head>", 1),
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": f"{csp}; style-src 'self' 'nonce-{nonce}'",
            },
        )

    paths = _APP_PATHS + (_WORKSPACE_PATHS if workspace else ())
    if network and workspace:
        paths += ("/network",)
    if layouts and workspace:
        _install_pwa(app, directory)
        paths += (
            "/workspace",
            "/p/{panel}",
            "/d/{document_id:uuid}",
            "/library",
            "/inbox",
            "/actions",
            "/templates",
            "/files/{device_id:uuid}",
        )
    if approvals and workspace:
        paths += ("/approvals",)
    if memory and workspace:
        paths += ("/memory", "/memory/review", "/imports", "/imports/{job_id}")
    for path in paths:
        app.add_api_route(path, shell, methods=["GET", "HEAD"], include_in_schema=False)
    assets = directory / "assets"
    if assets.is_dir():
        app.mount("/assets", BuildAssets(directory=assets), name="web-assets")
