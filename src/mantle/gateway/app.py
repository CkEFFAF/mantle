import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from http import HTTPStatus

import httpx2
import uvicorn
from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, JsonValue
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from mantle.auth.credential_cipher import CredentialCipher
from mantle.auth.mail import Mailer, MailMessage, configure_mailer
from mantle.auth.passwords import PasswordHasher
from mantle.auth.slider import SliderCodeMailer
from mantle.core.clock import SystemClock
from mantle.core.device_pki import load_device_ca
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.ids import UUID7Source
from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import load_secrets
from mantle.core.settings import Settings
from mantle.models.embedding import LocalEmbedder
from mantle.runtime.transfer_jobs import TransferJobs
from mantle.substrate.events import PostgresOutbox
from mantle.substrate.memory_access_record import AccessLogUnavailable
from mantle.substrate.memory_protocol import MemoryNotFound

from .conversation_summaries import run_summaries
from .device_links import install_challenge, run_device_links
from .device_work import install as install_device_work
from .episode_jobs import run_episodes
from .middleware import RequestContextMiddleware, error_json
from .protocol import Readiness
from .readiness import DatabaseProvider, DependencyReadiness
from .realtime import install as install_realtime
from .realtime import run_realtime
from .routes import (
    account,
    account_data,
    actions,
    admin,
    agents,
    background,
    bot_connectors,
    bots,
    channels,
    comments,
    connectors,
    context,
    continuity,
    conversations,
    daily,
    device_client,
    device_files,
    device_notes,
    device_overview,
    device_proxy,
    device_remote,
    device_sdk,
    device_sync,
    devices,
    documents,
    duties,
    episodes,
    evaluations,
    experiments,
    groups,
    guest,
    imports,
    inbox,
    layouts,
    learning,
    library,
    library_storage,
    login,
    mcp,
    memory,
    memory_audit,
    memory_policy,
    memory_spaces,
    mfa,
    network,
    office,
    panels,
    papers,
    passkeys,
    protected_memory,
    providers,
    records,
    recovery,
    refs,
    registration,
    research,
    reviews,
    rooms,
    routing,
    run_limits,
    scopes,
    search,
    settings_summary,
    sharing,
    skills,
    slider,
    step_up,
    tasks,
    tokens,
    transfers,
    triggers,
    usage,
    workflows,
    workspaces,
)
from .supervision import install as install_supervision
from .supervision import on_event, run_supervision
from .telemetry import JsonLogFormatter, Metrics, MetricsMiddleware, RequestLogFilter, serve_metrics
from .web import install_web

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


class FeaturesResponse(BaseModel):
    workspace: bool
    memory: bool | None = None
    layouts: bool | None = None
    approvals: bool | None = None
    network: bool | None = None
    library_transfers: bool | None = None


class _SliderMailer:
    def __init__(self, mailer: Mailer) -> None:
        self._mailer = mailer

    async def send_slider_code(self, recipient: str, code: str) -> None:
        await self._mailer.send(
            MailMessage(
                recipient, "Mantle registration challenge", f"Your registration code is {code}."
            )
        )


def _error_response(request: Request, error: MantleError) -> JSONResponse:
    response = error_json(
        error.code, error.message, error.status_code, request.state.request_id, error.details
    )
    response.headers.update(error.headers)
    return response


def create_app(
    settings: Settings | None = None,
    *,
    readiness: Readiness | None = None,
    ids: IdSource | None = None,
    metrics: Metrics | None = None,
    slider_mailer: SliderCodeMailer | None = None,
) -> FastAPI:
    config = settings if settings is not None else Settings()
    mailer = configure_mailer(config)
    databases = DatabaseProvider(config)
    probe = readiness if readiness is not None else DependencyReadiness(config, databases)
    next_id = ids if ids is not None else UUID7Source()
    observed = metrics or Metrics()
    observed.observe_pool(databases)
    clock = SystemClock()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        secrets = load_secrets(config.secrets_dir)
        app.state.secrets = secrets
        passwords = PasswordHasher(secrets.password_pepper, config.password_kdf)
        app.state.password_hasher = passwords
        observed.password_queue.set_function(lambda: passwords.waiting)
        app.state.credential_cipher = CredentialCipher(secrets.data_key)
        databases.audit_failure = observed.memory_audit_failures.inc
        databases.action_ids = next_id
        databases.action_keys = secrets.data_key
        app.state.databases = databases
        app.state.mailer = mailer
        if "m1" in config.features and config.device_endpoint is not None:
            device_clock: Clock = app.state.device_clock
            app.state.device_authority = load_device_ca(config.secrets_dir, device_clock)
        await databases.get()

        async def outbox() -> PostgresOutbox | None:
            database = await databases.get()
            return None if database is None else PostgresOutbox(database)

        try:
            async with (
                run_device_links(app, config),
                run_realtime(app, config, outbox, on_event=lambda stream: on_event(app, stream)),
                run_supervision(app, config),
                run_summaries(app, config),
                run_episodes(app, config),
            ):
                yield
        finally:
            if getattr(app.state, "transfer_jobs", None) is not None:
                await app.state.transfer_jobs.close()
            running = getattr(app.state, "supervisor", None)
            if running is not None:
                await running.shutdown()
            await app.state.embedding_http.aclose()
            await databases.close()

    app = FastAPI(
        title="Mantle",
        version="0.1.0.dev0",
        openapi_url="/v1/openapi.json",
        docs_url="/v1/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.embedding_model = config.embedding_model if "m3" in config.features else None
    app.state.local_background_models = "m3" in config.features
    app.state.experiment_analysis = "m7" in config.features
    app.state.agent_inventory = {"m2", "m6"} <= config.features
    app.state.action_permissions = "m5" in config.features
    app.state.approval_seconds = config.approval_seconds
    app.state.local_model_url = config.local_model_url
    app.state.local_model = config.local_model
    # Reused between searches, because a new TLS connection costs as much as the answer.
    app.state.embedding_http = httpx2.AsyncClient(
        trust_env=False, limits=httpx2.Limits(max_connections=8, keepalive_expiry=120)
    )
    app.state.embedder = (
        LocalEmbedder(config.embedding_socket, config.embedding_model)
        if "m3" in config.features and config.embedding_socket is not None
        else None
    )
    app.add_middleware(
        RequestContextMiddleware, ids=next_id, trusted_proxies=config.trusted_proxies
    )
    app.add_middleware(MetricsMiddleware, metrics=observed)
    api = APIRouter(prefix="/v1")

    @app.exception_handler(MantleError)
    async def mantle_error(request: Request, error: MantleError) -> JSONResponse:
        return _error_response(request, error)

    @app.exception_handler(MemoryNotFound)
    async def missing_memory(request: Request, error: MemoryNotFound) -> JSONResponse:
        return _error_response(
            request, MantleError(ErrorCode.NOT_FOUND, "Memory unavailable", status_code=404)
        )

    @app.exception_handler(AccessLogUnavailable)
    async def audit_error(request: Request, error: AccessLogUnavailable) -> JSONResponse:
        return _error_response(
            request,
            MantleError(ErrorCode.SERVICE_UNAVAILABLE, "Memory audit unavailable", status_code=503),
        )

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
        issues = error.errors()
        if any(issue["type"] == "locked_action" for issue in issues):
            return _error_response(
                request,
                MantleError(
                    ErrorCode.LOCKED_ACTION,
                    "This action requires confirmation",
                    status_code=422,
                ),
            )
        fields: list[JsonValue] = [
            {"location": list(issue["loc"]), "type": issue["type"]} for issue in issues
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

    if "m1" in config.features:

        @api.get(
            "/features",
            summary="Discover available client workspaces",
            response_model_exclude_none=True,
        )
        async def features() -> FeaturesResponse:
            return FeaturesResponse(
                workspace="m2" in config.features,
                memory=True if {"m2", "m3"} <= config.features else None,
                layouts=True if {"m2", "m4"} <= config.features else None,
                approvals=True if {"m2", "m5"} <= config.features else None,
                network=True if {"m2", "m6"} <= config.features else None,
                library_transfers=True if {"m2", "m4", "m6"} <= config.features else None,
            )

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
    if "m1" in config.features:
        if mailer is not None and config.public_url is None:
            raise ValueError("M1 registration with SMTP requires MANTLE_PUBLIC_URL")
        challenge_mailer = slider_mailer
        if challenge_mailer is None and mailer is not None:
            challenge_mailer = _SliderMailer(mailer)
        slider.install(app, clock=clock, ids=next_id, mailer=challenge_mailer)
        registration.install(
            app, clock=clock, ids=next_id, mailer=mailer, public_url=config.public_url
        )
        login.install(app, clock=clock, ids=next_id, mailer=mailer, metrics=observed)
        account.install(app)
        account_data.install(app)
        recovery.install(app, clock=clock, ids=next_id, mailer=mailer, public_url=config.public_url)
        mfa.install(app, clock=clock, ids=next_id)
        step_up.install(app)
        passkeys.install(app, public_url=config.public_url)
        tokens.install(app)
        if {"m2", "m7"} <= config.features:
            mcp.install(app, config.public_url)
        admin.install(app)
        if {"m2", "m6"} <= config.features:
            app.state.path_locks = [asyncio.Lock() for _ in range(64)]
            app.include_router(network.router)
            app.include_router(agents.router)
            app.state.transfer_jobs = TransferJobs()
            app.include_router(transfers.router)
            app.include_router(device_sync.router)
            app.include_router(guest.router)
        # Before the device routes, whose `/{device_id}` would take the word for an id.
        app.include_router(device_overview.router)
        app.include_router(device_client.router)
        app.include_router(device_sdk.router)
        app.include_router(background.router)
        app.include_router(run_limits.router)
        app.include_router(device_notes.router)
        devices.install(app, config, clock, next_id)
        sharing.install(app)
        if config.device_endpoint is not None and config.device_auth == "challenge":
            install_challenge(app)
        if "m2" in config.features:
            groups.install(app, clock=clock, ids=next_id)
            scopes.install(app, clock=clock, ids=next_id)
            records.install(app, clock=clock, ids=next_id)
            if "m3" in config.features:
                memory_audit.configure(app, clock, next_id)
                memory_policy.install(app)
                protected_memory.configure(app, clock, next_id)
            app.include_router(memory_spaces.router)
            memory.install(app, clock=clock, ids=next_id)
            refs.install(app, clock=clock, ids=next_id)
            search.install(app, clock=clock, expanded="m4" in config.features)
            providers.install(app, clock=clock, ids=next_id)
            usage.install(app, clock=clock, ids=next_id)
            app.include_router(settings_summary.router)
            routing.install(app, clock=clock)
            bots.install(app, clock=clock, ids=next_id)
            skills.install(app, clock=clock, ids=next_id)
            install_device_work(app, clock=clock, ids=next_id)
            device_proxy.install(app, config)
            device_remote.install(app, clock=clock, ids=next_id)
            experiments.install(app, clock=clock, ids=next_id)
            tasks.install(app, clock=clock, ids=next_id)
            if "m5" in config.features:
                triggers.install(app)
                app.state.panel_files = "m4" in config.features
                app.include_router(panels.router)
                app.state.workflow_import_slots = asyncio.Semaphore(2)
                app.include_router(workflows.router)
            conversations.install(app, clock=clock, ids=next_id)
            rooms.install(app)
            workspaces.install(app, clock=clock, ids=next_id)
            connectors.configure(app, clock, next_id)
            app.include_router(bot_connectors.router)
            daily.install(app, clock=clock, ids=next_id, public_url=config.public_url)
            learning.install(app, clock=clock, ids=next_id)
            app.include_router(duties.router)
            research.install(app, clock=clock, ids=next_id)
            app.include_router(reviews.router)
            papers.install(app, clock=clock, ids=next_id)
            if "m3" in config.features:
                episodes.install(app)
                evaluations.install(app)
                imports.install(app, config.storage_path)
                context.install(app)
            if "m4" in config.features:
                inbox.install(app, clock=clock)
                if "m5" in config.features:
                    app.state.channel_config = config
                    app.state.channel_ids = next_id
                    app.include_router(channels.router)
                actions.install(app, clock=clock)
                layouts.install(app, clock=clock, ids=next_id)
                continuity.install(app)
                # Before the library, whose /v1/library/{item_id} would match it.
                app.include_router(library_storage.router)
                library.install(app, config, clock, next_id)
                if "m6" in config.features:
                    app.include_router(transfers.library_router)
                app.include_router(documents.router)
                app.include_router(comments.router)
                office.install(app, config, clock)
                app.include_router(device_files.router)
            install_supervision(app, clock=clock, ids=next_id)
            install_realtime(app, config)
        install_web(
            app,
            config.web_dir,
            workspace="m2" in config.features,
            memory="m3" in config.features,
            layouts="m4" in config.features,
            approvals="m5" in config.features,
            network="m6" in config.features,
            office_url=config.office_url if {"m2", "m4"} <= config.features else None,
        )
    return app


def main() -> None:
    settings = Settings()
    handler = logging.StreamHandler()
    handler.addFilter(RequestLogFilter())
    handler.setFormatter(
        JsonLogFormatter()
        if settings.log_format == "json"
        else logging.Formatter("%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s")
    )
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    metrics = Metrics()
    with serve_metrics(settings.metrics_bind, metrics):
        uvicorn.run(
            create_app(settings, metrics=metrics),
            host=settings.host,
            port=settings.port,
            log_config=None,
            proxy_headers=False,
            access_log=False,
            ws="websockets-sansio",
            ws_max_size=1_048_576,
            ws_per_message_deflate="m2" not in settings.features,
        )
