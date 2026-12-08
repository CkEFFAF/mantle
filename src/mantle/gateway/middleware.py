"""Request ids and the last-resort error envelope, as plain ASGI middleware.

Unlike Starlette's ``BaseHTTPMiddleware`` this adds no task per request, keeps
``contextvars`` intact for the endpoint, and works for streaming and WebSocket scopes.
"""

import logging

from pydantic import JsonValue
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from mantle.core import context
from mantle.core.errors import ErrorBody, ErrorCode, ErrorEnvelope
from mantle.core.protocol import IdSource
from mantle.core.settings import TrustedProxies

from .proxy import resolve_client_ip

_LOGGER = logging.getLogger(__name__)
_MUTATING = {"POST", "PUT", "PATCH", "DELETE"}


def error_json(
    code: ErrorCode,
    message: str,
    status_code: int,
    request_id: str,
    details: dict[str, JsonValue] | None = None,
) -> JSONResponse:
    envelope = ErrorEnvelope(
        error=ErrorBody(code=code, message=message, details=details or {}, request_id=request_id)
    )
    return JSONResponse(envelope.model_dump(mode="json"), status_code=status_code)


class RequestContextMiddleware:
    def __init__(
        self, app: ASGIApp, *, ids: IdSource, trusted_proxies: TrustedProxies = ()
    ) -> None:
        self._app = app
        self._ids = ids
        self._trusted_proxies = trusted_proxies

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self._app(scope, receive, send)
            return

        request_id = str(self._ids())
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        state["client_ip"] = resolve_client_ip(
            scope.get("client"), scope["headers"], self._trusted_proxies
        )
        if scope["type"] == "http" and scope["method"] in _MUTATING:
            for name, value in scope["headers"]:
                if name == b"idempotency-key":
                    state["idempotency_key"] = value.decode("latin-1")
                    break
            else:
                state["idempotency_key"] = None
        token = context.request_id.set(request_id)
        user_token = context.user_id.set(None)
        device_token = context.device_id.set(None)
        started = False

        async def send_with_id(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        try:
            await self._app(scope, receive, send_with_id)
        except Exception as error:
            _LOGGER.error("Unhandled %s for request %s", type(error).__name__, request_id)
            if scope["type"] != "http" or started:
                raise
            response = error_json(
                ErrorCode.INTERNAL_ERROR, "Internal server error", 500, request_id
            )
            await response(scope, receive, send_with_id)
        finally:
            context.device_id.reset(device_token)
            context.user_id.reset(user_token)
            context.request_id.reset(token)
