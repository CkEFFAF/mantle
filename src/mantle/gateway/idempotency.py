"""Opt-in execution of JSON writes under an idempotency key."""

import hmac
import json
from collections.abc import Awaitable, Callable, Mapping, Set
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
from typing import Annotated

from fastapi import Depends, Request
from pydantic import JsonValue
from starlette.responses import JSONResponse, Response

from mantle.core.clock import SystemClock
from mantle.core.errors import ErrorBody, ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock
from mantle.core.redaction import is_sensitive_field, redact_text
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import TenantContext
from mantle.substrate.idempotency import PostgresIdempotencyStore
from mantle.substrate.idempotency_protocol import (
    HeldIdempotencyKey,
    IdempotencyScope,
    IdempotencyStore,
    StoredResponse,
    validate_idempotency_key,
)
from mantle.substrate.protocol import UnitOfWork

_LIFETIME = timedelta(hours=24)


@dataclass(frozen=True, slots=True)
class WriteResponse:
    status: int
    body: JsonValue
    headers: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not 200 <= self.status <= 599:
            raise ValueError("Invalid final HTTP status")


type Operation = Callable[[UnitOfWork | None], Awaitable[WriteResponse]]
type PrepareOperation = Callable[[UnitOfWork | None], Awaitable[None]]


class _RollbackResponse(Exception):
    def __init__(self, response: WriteResponse) -> None:
        super().__init__()
        self.response = response


def _canonical(value: JsonValue) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def request_scope(
    request: Request,
    tenant: TenantContext | None,
    *,
    browser_binding: bytes | None = None,
) -> IdempotencyScope:
    if tenant is not None:
        return IdempotencyScope(tenant)
    if browser_binding is not None:
        if len(browser_binding) != 32:
            raise ValueError("Expected a verified browser binding")
        fingerprint = sha256(b"mantle.idempotency.browser\0" + browser_binding).hexdigest()
        return IdempotencyScope(None, fingerprint)
    ip = getattr(request.state, "client_ip", None)
    if not isinstance(ip, str) or not ip:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "A trusted client address is required", status_code=422
        )
    fingerprint = sha256(_canonical([ip, request.headers.get("user-agent", "")[:512]])).hexdigest()
    return IdempotencyScope(None, fingerprint)


def request_digests(request: Request, payload: JsonValue, keys: KeyRing) -> tuple[bytes, ...]:
    target: list[JsonValue] = [
        request.method,
        request.url.path,
        [list(pair) for pair in request.query_params.multi_items()],
        payload,
    ]
    message = b"mantle.idempotency.request\0" + _canonical(target)
    return tuple(
        hmac.digest(key.get_secret_value(), message, "sha256")
        for key in (keys.active, *keys.previous.values())
    )


def _redact_response(value: JsonValue, secret_fields: Set[str]) -> tuple[JsonValue, bool]:
    if isinstance(value, dict):
        mapped: dict[str, JsonValue] = {}
        changed = False
        for name, item in value.items():
            if name in secret_fields or is_sensitive_field(name):
                mapped[name] = None
                changed |= item is not None
            else:
                mapped[name], nested = _redact_response(item, secret_fields)
                changed |= nested
        return mapped, changed
    if isinstance(value, list):
        cleaned = [_redact_response(item, secret_fields) for item in value]
        return [item for item, _ in cleaned], any(changed for _, changed in cleaned)
    if isinstance(value, str) and redact_text(value) != value:
        return None, True
    return value, False


def _persistent_response(result: WriteResponse, secret_fields: Set[str]) -> StoredResponse:
    source = result.body
    safe_code: str | None = None
    if (
        result.status >= 400
        and isinstance(source, dict)
        and isinstance(error := source.get("error"), dict)
    ):
        if isinstance(code := error.get("code"), str) and code in ErrorCode._value2member_map_:
            safe_code = code
            source = {
                **source,
                "error": {key: value for key, value in error.items() if key != "code"},
            }
    body, changed = _redact_response(source, secret_fields)
    if changed:
        if not isinstance(body, dict):
            raise ValueError("A write that returns a secret must use a JSON object")
        body["secret_shown"] = True
    if isinstance(body, dict) and isinstance(error := body.get("error"), dict):
        error.pop("request_id", None)
        if safe_code is not None:
            error["code"] = safe_code
    return StoredResponse(result.status, body)


def _error_reply(error: MantleError, request_id: str) -> WriteResponse:
    return WriteResponse(
        error.status_code,
        ErrorEnvelope(
            error=ErrorBody(
                code=error.code,
                message=error.message,
                details=error.details,
                request_id=request_id,
            )
        ).model_dump(mode="json"),
    )


def _replay(saved: StoredResponse, request_id: str) -> WriteResponse:
    body = saved.body
    if isinstance(body, dict) and isinstance(error := body.get("error"), dict):
        body = {**body, "error": {**error, "request_id": request_id}}
    return WriteResponse(saved.status, body, {"Idempotent-Replayed": "true"})


async def _lookup(
    held: HeldIdempotencyKey | None,
    hashes: tuple[bytes, ...],
    request_id: str,
    now: datetime,
    *,
    resume: bool = False,
) -> WriteResponse | None:
    if held is None:
        raise MantleError(
            ErrorCode.IDEMPOTENCY_IN_PROGRESS,
            "Another request is using this key",
            status_code=409,
        )
    if (previous := await held.lookup(now)) is not None:
        if not any(hmac.compare_digest(previous.digest, digest) for digest in hashes):
            raise MantleError(
                ErrorCode.IDEMPOTENCY_MISMATCH,
                "This key belongs to a different request",
                status_code=422,
            )
        if previous.response is None:
            if resume:
                return None
            raise MantleError(
                ErrorCode.IDEMPOTENCY_IN_PROGRESS,
                "Another request is using this key",
                status_code=409,
            )
        return _replay(previous.response, request_id)
    return None


async def execute_idempotently(
    store: IdempotencyStore,
    scope: IdempotencyScope,
    key: str,
    hashes: tuple[bytes, ...],
    clock: Clock,
    operation: Operation,
    *,
    request_id: str,
    secret_fields: Set[str] = frozenset(),
    prepare: PrepareOperation | None = None,
    resume: bool = False,
) -> WriteResponse:
    try:
        async with store.hold(scope, key) as held:
            now = clock.now()
            if (saved := await _lookup(held, hashes, request_id, now, resume=resume)) is not None:
                return saved
            assert held is not None
            await held.claim(hashes[0], now + _LIFETIME)
            try:
                if prepare is not None:
                    await prepare(held.work)
                async with held.savepoint():
                    result = await operation(held.work)
                    if result.status >= 400:
                        raise _RollbackResponse(result)
            except MantleError as error:
                if not 400 <= error.status_code < 500:
                    raise
                result = _error_reply(error, request_id)
            except _RollbackResponse as rolled_back:
                if rolled_back.response.status >= 500:
                    raise
                result = rolled_back.response
            await held.finish(_persistent_response(result, secret_fields))
            return result
    except _RollbackResponse as rolled_back:
        return rolled_back.response


class RequestIdempotency:
    def __init__(self, request: Request) -> None:
        self._request = request

    async def _binding(
        self, tenant: TenantContext | None, payload: JsonValue, browser_binding: bytes | None
    ) -> tuple[PostgresIdempotencyStore, IdempotencyScope, str, tuple[bytes, ...]]:
        request = self._request
        keys = request.headers.getlist("Idempotency-Key")
        try:
            if len(keys) != 1:
                raise ValueError("Exactly one idempotency key is supported")
            validate_idempotency_key(keys[0])
        except ValueError:
            raise MantleError(
                ErrorCode.VALIDATION_FAILED, "Invalid Idempotency-Key", status_code=422
            ) from None
        provider = request.app.state.databases
        if (database := await provider.get()) is None:
            raise MantleError(
                ErrorCode.SERVICE_UNAVAILABLE, "Database unavailable", status_code=503
            )
        return (
            PostgresIdempotencyStore(database),
            request_scope(request, tenant, browser_binding=browser_binding),
            keys[0],
            request_digests(request, payload, request.app.state.secrets.token_hmac_key),
        )

    async def reserve[T](
        self,
        tenant: TenantContext,
        payload: JsonValue,
        operation: Callable[[UnitOfWork | None], Awaitable[T]],
    ) -> T:
        """Persist an external operation's fenced intent and key in one short
        transaction. Only matching requests may resume and finalize this key.
        """
        if "Idempotency-Key" not in self._request.headers:
            return await operation(None)
        store, scope, key, hashes = await self._binding(tenant, payload, None)
        async with store.hold(scope, key) as held:
            now = SystemClock().now()
            if (
                await _lookup(held, hashes, self._request.state.request_id, now, resume=True)
                is not None
            ):
                raise MantleError(
                    ErrorCode.IDEMPOTENCY_IN_PROGRESS,
                    "Request just completed. Retry for receipt",
                    status_code=409,
                )
            assert held is not None
            await held.claim(hashes[0], now + _LIFETIME)
            return await operation(held.work)

    async def replay(
        self, tenant: TenantContext, payload: JsonValue, *, resume: bool = False
    ) -> Response | None:
        """Check a receipt before external preparation without pinning a pool
        connection during I/O. execute() still rechecks under the write lock.
        """
        if "Idempotency-Key" not in self._request.headers:
            return None
        store, scope, key, hashes = await self._binding(tenant, payload, None)
        async with store.hold(scope, key) as held:
            saved = await _lookup(
                held, hashes, self._request.state.request_id, SystemClock().now(), resume=resume
            )
        return _http_response(saved) if saved is not None else None

    async def execute(
        self,
        tenant: TenantContext | None,
        payload: JsonValue,
        operation: Operation,
        *,
        secret_fields: Set[str] = frozenset(),
        prepare: PrepareOperation | None = None,
        browser_binding: bytes | None = None,
        resume: bool = False,
    ) -> Response:
        request = self._request
        keys = request.headers.getlist("Idempotency-Key")
        if not keys:
            if prepare is not None:
                await prepare(None)
            result = await operation(None)
        else:
            store, scope, key, hashes = await self._binding(tenant, payload, browser_binding)
            result = await execute_idempotently(
                store,
                scope,
                key,
                hashes,
                SystemClock(),
                operation,
                request_id=request.state.request_id,
                secret_fields=secret_fields,
                prepare=prepare,
                resume=resume,
            )
        return _http_response(result)


def _http_response(result: WriteResponse) -> Response:
    if result.status in (204, 304):
        return Response(status_code=result.status, headers=result.headers)
    return JSONResponse(result.body, status_code=result.status, headers=result.headers)


async def idempotency(request: Request) -> RequestIdempotency:
    """Declare this dependency on a write route and execute it after auth checks."""
    return RequestIdempotency(request)


IdempotentRequest = Annotated[RequestIdempotency, Depends(idempotency)]
