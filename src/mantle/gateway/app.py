import logging
from http import HTTPStatus

import uvicorn
from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, JsonValue
from starlette.exceptions import HTTPException
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import JSONResponse, Response

from mantle.core.errors import ErrorBody, ErrorCode, ErrorEnvelope, MantleError
from mantle.core.ids import UUID7Source
from mantle.core.protocol import IdSource
from mantle.core.settings import Settings

from .protocol import Readiness
from .readiness import DependencyReadiness

_LOGGER = logging.getLogger(__name__)
_HTTP_CODES = {
    400: ErrorCode.VALIDATION_FAILED,
    401: ErrorCode.UNAUTHENTICATED,
    403: ErrorCode.FORBIDDEN,
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.METHOD_NOT_ALLOWED,
    422: ErrorCode.VALIDATION_FAILED,
    429: ErrorCode.RATE_LIMITED,
    503: ErrorCode.SERVICE_UNAVAILABLE,
}


class HealthResponse(BaseModel):
    status: str


def _error_response(request: Request, error: MantleError) -> JSONResponse:
    envelope = ErrorEnvelope(
        error=ErrorBody(
            code=error.code,
            message=error.message,
            details=error.details,
            request_id=request.state.request_id,
        )
    )
    return JSONResponse(envelope.model_dump(mode="json"), status_code=error.status_code)


def create_app(
    settings: Settings | None = None,
    *,
    readiness: Readiness | None = None,
    ids: IdSource | None = None,
) -> FastAPI:
    config = settings if settings is not None else Settings()
    probe = readiness if readiness is not None else DependencyReadiness(config)
    next_id = ids if ids is not None else UUID7Source()
    app = FastAPI(
        title="Mantle",
        version="0.1.0.dev0",
        openapi_url="/v1/openapi.json",
        docs_url="/v1/docs",
        redoc_url=None,
    )
    api = APIRouter(prefix="/v1")

    @app.middleware("http")
    async def request_context(request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = str(next_id())
        request.state.request_id = request_id
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            request.state.idempotency_key = request.headers.get("Idempotency-Key")
        try:
            response = await call_next(request)
        except Exception as error:
            _LOGGER.error("Unhandled %s for request %s", type(error).__name__, request_id)
            response = _error_response(
                request,
                MantleError(ErrorCode.INTERNAL_ERROR, "Internal server error", status_code=500),
            )
        response.headers["X-Request-ID"] = request_id
        return response

    @app.exception_handler(MantleError)
    async def mantle_error(request: Request, error: MantleError) -> JSONResponse:
        return _error_response(request, error)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException) -> JSONResponse:
        try:
            message = HTTPStatus(error.status_code).phrase
        except ValueError:
            message = "Request failed"
        response = _error_response(
            request,
            MantleError(
                _HTTP_CODES.get(error.status_code, ErrorCode.HTTP_ERROR),
                message,
                status_code=error.status_code,
            ),
        )
        if error.headers:
            response.headers.update(error.headers)
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
        fields: list[JsonValue] = [
            {"location": list(issue["loc"]), "type": issue["type"]} for issue in error.errors()
        ]
        return _error_response(
            request,
            MantleError(
                ErrorCode.VALIDATION_FAILED,
                "Request validation failed",
                status_code=422,
                details={"fields": fields},
            ),
        )

    @api.get("/health", summary="Check whether the gateway is running")
    async def health() -> HealthResponse:
        return HealthResponse(status="ok")

    @api.get(
        "/ready",
        summary="Check the database and storage",
        responses={503: {"model": ErrorEnvelope, "description": "A dependency is unavailable"}},
    )
    async def ready() -> HealthResponse:
        unavailable = await probe.unavailable()
        if unavailable:
            checks: list[JsonValue] = list(unavailable)
            raise MantleError(
                ErrorCode.SERVICE_UNAVAILABLE,
                "A required dependency is unavailable",
                status_code=503,
                details={"dependencies": checks},
            )
        return HealthResponse(status="ok")

    app.include_router(api)
    return app


def main() -> None:
    settings = Settings()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)
