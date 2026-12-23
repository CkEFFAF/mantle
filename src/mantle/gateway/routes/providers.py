"""Model provider accounts, the model list and per-user model choices (M2-08)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Literal, NoReturn, Self
from uuid import UUID

import httpx2
from fastapi import APIRouter, Depends, FastAPI, Path, Request, Response
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    JsonValue,
    SecretStr,
    StringConstraints,
    model_validator,
)

from mantle.auth.credential_cipher import CredentialCipher
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.models.adapters import Adapter as ProviderAdapter
from mantle.models.adapters import adapter_for
from mantle.models.embedding import (
    CLOUDFLARE_URL,
    QWEN,
    CloudflareEmbedder,
    EmbeddingRefused,
    EmbeddingUnavailable,
)
from mantle.models.hosted_completion import HostedPricing, is_hosted_snapshot
from mantle.models.protocol import ProviderAuthError, ProviderError
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.providers import PostgresInstanceProviderStore, PostgresProviderStore
from mantle.substrate.providers_protocol import (
    AccountChanges,
    AccountConflict,
    AccountDraft,
    AccountNotFound,
    AccountStatus,
    Adapter,
    CatalogModel,
    ChatAdapter,
    ProviderAccount,
    SealedSecret,
    mask,
)

from ..authentication import (
    AdminPrincipal,
    BrowserPrincipal,
    RecentAdmin,
    RecentPrincipal,
    identity_database,
)
from ..go_catalog import keep_go_catalog, refresh_go_catalog
from ..idempotency import IdempotentRequest, WriteResponse

router = APIRouter(tags=["model providers"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication or recent confirmation required"},
    403: {"model": ErrorEnvelope, "description": "Browser permission or CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Provider account unavailable"},
    409: {"model": ErrorEnvelope, "description": "The account changed since it was read"},
    422: {"model": ErrorEnvelope, "description": "Invalid provider account"},
    503: {"model": ErrorEnvelope, "description": "Provider storage unavailable"},
}
_READ = {"x-mantle-idempotent": False}
_RECENT = {"x-mantle-idempotent": False, "x-mantle-step-up": True}
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Credential = Annotated[SecretStr, Field(min_length=8, max_length=512)]
ModelName = Annotated[str, Path(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:/@-]+$")]


def _url(value: HttpUrl | None) -> str | None:
    return None if value is None else str(value).rstrip("/")


def _embeds(base_url: str | None) -> bool:
    return base_url is not None and CLOUDFLARE_URL.fullmatch(base_url) is not None


class Allowed(BaseModel):
    model_config = ConfigDict(extra="forbid")

    users: list[UUID] = Field(default_factory=list, max_length=500)
    groups: list[UUID] = Field(default_factory=list, max_length=100)
    everyone: bool = False


class Restrictions(BaseModel):
    """Which of the owner's bots and projects may use a personal account (empty: all)."""

    model_config = ConfigDict(extra="forbid")

    bots: list[UUID] = Field(default_factory=list, max_length=200)
    projects: list[Annotated[str, StringConstraints(max_length=1024)]] = Field(
        default_factory=list, max_length=200
    )


class CreateAccount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adapter: Adapter
    label: Label
    base_url: HttpUrl | None = None
    credential: Credential
    allowed: Restrictions = Field(default_factory=Restrictions)
    note: Note = ""

    @model_validator(mode="after")
    def _cloudflare_address(self) -> Self:
        if self.adapter == "cloudflare" and not _embeds(_url(self.base_url)):
            raise ValueError("A Cloudflare account needs its Workers AI address")
        return self


class UpdateAccount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    label: Label | None = None
    base_url: HttpUrl | None = None
    credential: Credential | None = None
    allowed: Restrictions | None = None
    note: Note | None = None


class CreateInstanceAccount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adapter: ChatAdapter
    label: Label
    base_url: HttpUrl | None = None
    credential: Credential
    allowed: Allowed = Field(default_factory=Allowed)


class UpdateInstanceAccount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: Label | None = None
    base_url: HttpUrl | None = None
    credential: Credential | None = None
    allowed: Allowed | None = None


class AccountReply(BaseModel):
    id: UUID
    kind: Literal["user", "instance"]
    adapter: Adapter
    label: str
    base_url: str | None
    masked_hint: str
    status: AccountStatus
    last_checked_at: datetime | None
    updated_at: datetime
    allowed: dict[str, JsonValue]
    version: int
    note: str = ""


class ModelReply(BaseModel):
    account_id: UUID
    adapter: Adapter
    model: str
    info: dict[str, JsonValue]
    enabled: bool


class CheckReply(BaseModel):
    status: AccountStatus
    models: list[str]


class Toggle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


class CatalogCapabilities(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tools: bool = False
    json_output: bool = Field(default=False, alias="json")
    vision: bool = False
    reasoning: bool = False
    context_window: int | None = Field(default=None, ge=1024, le=2_000_000, strict=True)
    hosted_fallback: HostedPricing | None = None


def _reply(account: ProviderAccount) -> AccountReply:
    return AccountReply(
        id=account.id,
        kind=account.kind,
        adapter=account.adapter,
        label=account.label,
        base_url=account.base_url,
        masked_hint=account.masked_hint,
        status=account.status,
        last_checked_at=account.last_checked_at,
        updated_at=account.updated_at,
        allowed=account.allowed,
        version=account.version,
        note=account.note,
    )


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, AccountConflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The account changed since it was read",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    raise MantleError(
        ErrorCode.NOT_FOUND, "Provider account unavailable", status_code=404
    ) from None


def _cipher(request: Request) -> CredentialCipher:
    found = request.app.state.credential_cipher
    assert isinstance(found, CredentialCipher)
    return found


def _seal(request: Request, account_id: UUID, credential: SecretStr) -> tuple[SealedSecret, str]:
    cipher = _cipher(request)
    value = credential.get_secret_value()
    sealed = cipher.encrypt(account_id, value.encode())
    return SealedSecret(sealed.ciphertext, sealed.key_id), mask(value)


async def stores(request: Request) -> tuple[PostgresProviderStore, PostgresInstanceProviderStore]:
    database = await identity_database(request)
    clock: Clock = request.app.state.provider_clock
    return (
        PostgresProviderStore(database, PostgresEventLog(database, clock)),
        PostgresInstanceProviderStore(database),
    )


Stores = Annotated[tuple[PostgresProviderStore, PostgresInstanceProviderStore], Depends(stores)]


def _now(request: Request) -> datetime:
    clock: Clock = request.app.state.provider_clock
    return clock.now()


@router.get("/v1/providers", openapi_extra=_READ, responses=_ERRORS)
async def list_providers(
    response: Response, principal: BrowserPrincipal, found: Stores
) -> list[AccountReply]:
    response.headers["Cache-Control"] = "no-store"
    return [_reply(account) for account in await found[0].list_accounts(principal.tenant())]


@router.post(
    "/v1/providers",
    status_code=201,
    response_model=AccountReply,
    openapi_extra={**_RECENT, "x-mantle-idempotent": True},
    responses=_ERRORS,
)
async def create_provider(
    body: CreateAccount,
    request: Request,
    principal: RecentPrincipal,
    found: Stores,
    idem: IdempotentRequest,
) -> Response:
    tenant = principal.tenant()
    ids: IdSource = request.app.state.provider_ids
    now = _now(request)

    async def create(work: UnitOfWork | None) -> WriteResponse:
        account_id = ids()
        secret, hint = _seal(request, account_id, body.credential)
        draft = AccountDraft(
            account_id,
            body.adapter,
            body.label,
            _url(body.base_url),
            secret,
            hint,
            body.allowed.model_dump(mode="json"),
            body.note,
        )
        account = await found[0].create(tenant, draft, now, work=work)
        return WriteResponse(201, _reply(account).model_dump(mode="json"))

    payload = body.model_dump(mode="json", exclude={"credential"})
    response = await idem.execute(tenant, payload, create)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.patch("/v1/providers/{account_id}", openapi_extra=_RECENT, responses=_ERRORS)
async def update_provider(
    account_id: UUID,
    body: UpdateAccount,
    request: Request,
    principal: RecentPrincipal,
    found: Stores,
) -> AccountReply:
    if body.base_url is not None and not _embeds(_url(body.base_url)):
        current = await found[0].get(principal.tenant(), account_id)
        if current is not None and current.adapter == "cloudflare":
            raise MantleError(
                ErrorCode.VALIDATION_FAILED,
                "A Cloudflare account needs its Workers AI address",
                status_code=422,
            )
    secret, hint = (
        (None, None) if body.credential is None else _seal(request, account_id, body.credential)
    )
    changes = AccountChanges(
        body.label,
        _url(body.base_url),
        secret,
        hint,
        None if body.allowed is None else body.allowed.model_dump(mode="json"),
        body.note,
    )
    try:
        account = await found[0].update(
            principal.tenant(), account_id, changes, body.version, _now(request)
        )
    except (AccountNotFound, AccountConflict) as error:
        _fail(error)
    return _reply(account)


@router.delete(
    "/v1/providers/{account_id}", status_code=204, openapi_extra=_RECENT, responses=_ERRORS
)
async def delete_provider(account_id: UUID, principal: RecentPrincipal, found: Stores) -> Response:
    try:
        await found[0].delete(principal.tenant(), account_id)
    except AccountNotFound as error:
        _fail(error)
    return Response(status_code=204)


_CHECK_TIMEOUT = httpx2.Timeout(15.0, connect=5.0)
# A model that reasons first may be silent for a minute or more, and an answer that is not
# streamed only arrives once it is complete. Stay below the 135 s a background job may run.
ANSWER_TIMEOUT = httpx2.Timeout(120.0, connect=5.0)


@asynccontextmanager
async def account_adapter(
    app: FastAPI,
    account: ProviderAccount,
    sealed: SealedSecret,
    *,
    hosted: bool = False,
    timeout: httpx2.Timeout = _CHECK_TIMEOUT,
) -> AsyncIterator[ProviderAdapter]:
    """An adapter holding the decrypted credential only while the block runs."""
    cipher: CredentialCipher = app.state.credential_cipher
    key = cipher.decrypt(account.id, sealed.ciphertext, sealed.kid).decode()
    shared: httpx2.AsyncClient | None = getattr(app.state, "provider_http", None)
    if shared is not None:
        yield adapter_for(account.adapter, account.base_url, key, shared)
        return
    async with httpx2.AsyncClient(timeout=timeout, trust_env=not hosted) as client:
        yield adapter_for(account.adapter, account.base_url, key, client)


async def _probe_embeddings(
    request: Request, account: ProviderAccount, sealed: SealedSecret
) -> CheckReply:
    """Embed one fixed word: it proves the address, the token and the model together."""
    key = _cipher(request).decrypt(account.id, sealed.ciphertext, sealed.kid).decode()
    state = request.app.state
    try:
        model = CloudflareEmbedder(
            account.base_url or "", key, state.embedding_http, state.embedding_model or QWEN
        )
        await model.embed(["Mantle"])
    except EmbeddingRefused:
        return CheckReply(status="invalid", models=[])
    except EmbeddingUnavailable:
        return CheckReply(status="unreachable", models=[])
    return CheckReply(status="ok", models=[model.model])


async def _probe(request: Request, account: ProviderAccount, sealed: SealedSecret) -> CheckReply:
    """List the account's models; the answer decides the account status."""
    if account.adapter == "cloudflare":
        return await _probe_embeddings(request, account, sealed)
    try:
        async with account_adapter(request.app, account, sealed) as adapter:
            names = await adapter.list_models()
    except ProviderAuthError:
        return CheckReply(status="invalid", models=[])
    except ProviderError:
        return CheckReply(status="unreachable", models=[])
    return CheckReply(status="ok", models=names[:500])


@router.post("/v1/providers/{account_id}/test", openapi_extra=_READ, responses=_ERRORS)
async def check_provider(
    account_id: UUID, request: Request, principal: BrowserPrincipal, found: Stores
) -> CheckReply:
    ctx = principal.tenant()
    try:
        account, sealed = await found[0].credential(ctx, account_id)
    except AccountNotFound as error:
        _fail(error)
    if account.kind != "user":
        _fail(AccountNotFound(account_id))
    reply = await _probe(request, account, sealed)
    await found[0].set_status(ctx, account.id, reply.status, _now(request))
    if account.adapter == "opencode_go" and reply.status == "ok":
        await refresh_go_catalog(request.app, found[1], _now(request))
    return reply


@router.get("/v1/models", openapi_extra=_READ, responses=_ERRORS)
async def list_models(
    request: Request, response: Response, principal: BrowserPrincipal, found: Stores
) -> list[ModelReply]:
    response.headers["Cache-Control"] = "no-store"
    tenant = principal.tenant()
    accounts = await found[0].list_accounts(tenant)
    choices = await found[0].enabled(tenant)
    catalog = await found[1].list_models()
    keep_go_catalog(request.app, found[1], accounts, catalog, _now(request))
    return [
        ModelReply(
            account_id=account.id,
            adapter=account.adapter,
            model=entry.model,
            info=entry.info,
            enabled=choices.get((account.id, entry.model), True),
        )
        for account in accounts
        for entry in catalog
        if entry.adapter == account.adapter and not entry.info.get("retired")
    ]


@router.patch(
    "/v1/models/{account_id}/{model:path}", status_code=204, openapi_extra=_READ, responses=_ERRORS
)
async def toggle_model(
    account_id: UUID,
    model: ModelName,
    body: Toggle,
    request: Request,
    principal: BrowserPrincipal,
    found: Stores,
) -> Response:
    try:
        await found[0].set_enabled(
            principal.tenant(), account_id, model, body.enabled, _now(request)
        )
    except AccountNotFound as error:
        _fail(error)
    return Response(status_code=204)


@router.put(
    "/admin/v1/models/{adapter}/{model:path}",
    status_code=204,
    openapi_extra=_RECENT,
    responses=_ERRORS,
)
async def save_catalog_model(
    adapter: ChatAdapter,
    model: ModelName,
    body: CatalogCapabilities,
    request: Request,
    principal: RecentAdmin,
    found: Stores,
) -> Response:
    del principal
    if body.hosted_fallback is not None and (
        adapter != "openai" or not body.json_output or not is_hosted_snapshot(model)
    ):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED,
            "Hosted fallback requires a dated OpenAI model snapshot with JSON support",
            status_code=422,
        )
    catalog = found[1]
    existing = next(
        (
            entry
            for entry in await catalog.list_models()
            if (entry.adapter, entry.model) == (adapter, model)
        ),
        None,
    )
    exclude = {"hosted_fallback", "context_window"} - body.model_fields_set
    changes = body.model_dump(mode="json", by_alias=True, exclude=exclude)
    info: JsonObject = {**(existing.info if existing else {}), **changes}
    await catalog.upsert_model(
        CatalogModel(adapter, model, info, existing.prices if existing else [], _now(request))
    )
    return Response(status_code=204)


@router.get("/admin/v1/providers", openapi_extra=_READ, responses=_ERRORS)
async def list_instance_providers(
    response: Response, principal: AdminPrincipal, found: Stores
) -> list[AccountReply]:
    del principal
    response.headers["Cache-Control"] = "no-store"
    return [_reply(account) for account in await found[1].list_instance()]


@router.post("/admin/v1/providers", status_code=201, openapi_extra=_RECENT, responses=_ERRORS)
async def create_instance_provider(
    body: CreateInstanceAccount, request: Request, principal: RecentAdmin, found: Stores
) -> AccountReply:
    del principal
    ids: IdSource = request.app.state.provider_ids
    account_id = ids()
    secret, hint = _seal(request, account_id, body.credential)
    allowed: JsonObject = body.allowed.model_dump(mode="json")
    draft = AccountDraft(
        account_id, body.adapter, body.label, _url(body.base_url), secret, hint, allowed
    )
    await found[1].put_instance(draft, _now(request))
    created = [a for a in await found[1].list_instance() if a.id == account_id]
    return _reply(created[0])


@router.patch("/admin/v1/providers/{account_id}", openapi_extra=_RECENT, responses=_ERRORS)
async def update_instance_provider(
    account_id: UUID,
    body: UpdateInstanceAccount,
    request: Request,
    principal: RecentAdmin,
    found: Stores,
) -> AccountReply:
    del principal
    secret, hint = (
        (None, None) if body.credential is None else _seal(request, account_id, body.credential)
    )
    changes = AccountChanges(
        body.label,
        _url(body.base_url),
        secret,
        hint,
        None if body.allowed is None else body.allowed.model_dump(mode="json"),
    )
    if not await found[1].update_instance(account_id, changes, _now(request)):
        _fail(AccountNotFound())
    return _reply(next(a for a in await found[1].list_instance() if a.id == account_id))


@router.delete(
    "/admin/v1/providers/{account_id}", status_code=204, openapi_extra=_RECENT, responses=_ERRORS
)
async def delete_instance_provider(
    account_id: UUID, principal: RecentAdmin, found: Stores
) -> Response:
    del principal
    if not await found[1].delete_instance(account_id):
        _fail(AccountNotFound())
    return Response(status_code=204)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.provider_clock = clock
    app.state.provider_ids = ids
    app.include_router(router)
