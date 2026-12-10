"""Issue, verify and authorize personal access tokens."""

import logging
import re
import secrets
from base64 import b32decode, b32encode
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hmac import compare_digest, digest
from uuid import UUID

from mantle.core import context
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.grants import GrantOperation, covers, grant_scope, parse_operation
from mantle.core.principal import Grant, Principal, PrincipalKind
from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import KeyRing
from mantle.core.tenancy import GLOBAL_OWNER_ID
from mantle.substrate.auth_protocol import (
    TOKEN_TOUCH_INTERVAL,
    TokenDraft,
    TokenInfo,
    TokenListing,
    TokenStore,
    TokenWriteResult,
)
from mantle.substrate.events_protocol import EventActor, EventDraft
from mantle.substrate.protocol import Owner, UnitOfWork

from .principal import _issue_principal
from .sessions import authentication_required, browser_session_id, step_up_required, stepped_session

_TOKEN = re.compile(r"mtl_pat_([A-Z2-7]{8})_([A-Z2-7]{52})")
_MAX_LIFETIME = timedelta(days=365)
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class IssuedToken:
    info: TokenInfo
    grants: tuple[Grant, ...]
    token: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class TokenPage:
    items: tuple[TokenListing, ...]
    next_cursor: UUID | None


@dataclass(frozen=True, slots=True)
class VerifiedToken:
    principal: Principal
    authenticated_at: datetime
    touch: bool


def _encode(value: bytes) -> str:
    return b32encode(value).rstrip(b"=").decode("ascii")


def _invalid(field_name: str) -> MantleError:
    return MantleError(
        ErrorCode.VALIDATION_FAILED,
        "Invalid access token request",
        status_code=422,
        details={"field": field_name},
    )


def _missing() -> MantleError:
    return MantleError(ErrorCode.NOT_FOUND, "Resource was not found", status_code=404)


def _check_write(result: TokenWriteResult) -> None:
    match result:
        case "done":
            return
        case "not_found":
            raise _missing()
        case "step_up_required":
            raise step_up_required()
        case "scope_forbidden":
            raise MantleError(
                ErrorCode.SCOPE_FORBIDDEN, "Scope cannot be delegated", status_code=403
            )
        case "prefix_conflict":
            raise MantleError(
                ErrorCode.SERVICE_UNAVAILABLE, "Could not issue an access token", status_code=503
            )
        case "unauthenticated":
            raise authentication_required()


class TokenService:
    def __init__(self, store: TokenStore, keys: KeyRing, clock: Clock, ids: IdSource) -> None:
        self._store = store
        self._keys = keys
        self._verification_keys = keys.keys_by_id()
        self._clock = clock
        self._ids = ids

    async def create(
        self,
        principal: Principal,
        name: str,
        expires_at: datetime,
        grants: tuple[Grant, ...],
        *,
        work: UnitOfWork | None = None,
    ) -> IssuedToken:
        now = self._clock.now()
        session_id = stepped_session(principal, now)
        name = name.strip()
        if not 1 <= len(name) <= 100 or not name.isprintable():
            raise _invalid("name")
        if expires_at.utcoffset() is None or not now < expires_at <= now + _MAX_LIFETIME:
            raise _invalid("expires_at")
        try:
            if not 1 <= len(grants) <= 32 or len(set(grants)) != len(grants):
                raise ValueError("Invalid grants")
            for grant in grants:
                grant_scope(grant.scope_pattern)
                if not 1 <= len(grant.ops) <= 32 or len(set(grant.ops)) != len(grant.ops):
                    raise ValueError("Invalid grant operations")
                for operation in grant.ops:
                    parse_operation(operation)
        except ValueError:
            raise _invalid("grants") from None

        tenant = principal.tenant()
        token_id = self._ids()
        issued_grants = tuple((self._ids(), grant) for grant in grants)
        key = self._keys.active.get_secret_value()
        for _ in range(3):
            prefix = _encode(secrets.token_bytes(5))
            secret = secrets.token_bytes(32)
            info = TokenInfo(token_id, name, prefix, now, expires_at)
            draft = TokenDraft(
                info, session_id, digest(key, secret, "sha256"), self._keys.active_id, issued_grants
            )
            result = await self._store.create_token(tenant, draft, work=work)
            if result == "prefix_conflict":
                continue
            _check_write(result)
            return IssuedToken(info, grants, f"mtl_pat_{prefix}_{_encode(secret)}")
        _check_write("prefix_conflict")
        raise AssertionError("A prefix conflict must raise an error")

    async def list(self, principal: Principal, *, limit: int, cursor: UUID | None) -> TokenPage:
        browser_session_id(principal)
        if not 1 <= limit <= 100:
            raise _invalid("limit")
        rows = await self._store.list_tokens(principal.tenant(), before=cursor, limit=limit + 1)
        items = tuple(rows[:limit])
        return TokenPage(items, items[-1].info.id if len(rows) > limit else None)

    async def revoke(
        self, principal: Principal, token_id: UUID, *, work: UnitOfWork | None = None
    ) -> None:
        session_id = browser_session_id(principal)
        _check_write(
            await self._store.revoke_token(
                principal.tenant(), token_id, session_id, self._clock.now(), work=work
            )
        )

    async def authenticate_bearer(self, value: str) -> VerifiedToken | None:
        parsed = _TOKEN.fullmatch(value)
        if parsed is None:
            return None
        prefix, encoded = parsed.groups()
        secret = b32decode(encoded + "====")
        if not compare_digest(_encode(secret), encoded):
            return None
        row = await self._store.resolve_token_prefix(prefix)
        if row is None or row.kind != "personal":
            return None
        key = self._verification_keys.get(row.key_id)
        if key is None or not compare_digest(
            digest(key.get_secret_value(), secret, "sha256"), row.secret_hash
        ):
            return None
        now = self._clock.now()
        if row.revoked_at is not None or row.expires_at <= now:
            return None
        identity = _issue_principal(kind=PrincipalKind.PAT, user_id=row.owner_id, token_id=row.id)
        authorization = await self._store.authorize_token(identity.tenant(), row.id, now)
        if authorization is None:
            return None
        principal = _issue_principal(
            kind=PrincipalKind.PAT,
            user_id=row.owner_id,
            token_id=row.id,
            grants=authorization.grants,
        )
        touch = (
            authorization.last_used_at is None
            or now - authorization.last_used_at >= TOKEN_TOUCH_INTERVAL
        )
        return VerifiedToken(principal, now, touch)

    async def touch(self, verified: VerifiedToken) -> None:
        principal = verified.principal
        assert principal.token_id is not None
        try:
            await self._store.touch_token(
                principal.tenant(), principal.token_id, verified.authenticated_at
            )
        except Exception:
            _LOGGER.warning("Access token usage update failed")

    async def require_grant(
        self,
        principal: Principal,
        operation: GrantOperation,
        scope: str,
        *,
        qualifier: str | None = None,
        include_descendants: bool = False,
    ) -> None:
        try:
            if grant_scope(scope) != scope:
                raise ValueError("Expected an exact scope")
        except ValueError:
            raise _missing() from None
        root = scope.partition("/")[0]
        personal_root = f"user:{principal.user_id}"
        visible_roots = {
            personal_root,
            f"global:{GLOBAL_OWNER_ID}",
            *(f"group:{gid}" for gid in principal.group_ids),
        }
        if principal.kind is PrincipalKind.SESSION:
            if root not in visible_roots:
                raise _missing()
            return
        if principal.kind is not PrincipalKind.PAT or principal.token_id is None:
            raise authentication_required()
        if root not in visible_roots:
            error = _missing()
        else:
            matching = [
                grant for grant in principal.grants if covers(grant, scope, operation, qualifier)
            ]
            has_coverage = bool(matching) and (
                not include_descendants
                or any(grant.scope_pattern.endswith("/**") for grant in matching)
            )
            if not has_coverage:
                error = MantleError(
                    ErrorCode.SCOPE_FORBIDDEN,
                    "Access token does not grant this operation",
                    status_code=403,
                )
            elif any(grant.confirm != "never" for grant in matching) or (
                include_descendants
                and any(
                    grant.confirm != "never"
                    and (child := grant.scope_pattern.removesuffix("/**")).startswith(scope + "/")
                    and covers(grant, child, operation, qualifier)
                    for grant in principal.grants
                )
            ):
                error = MantleError(
                    ErrorCode.APPROVAL_REQUIRED, "This operation requires approval", status_code=403
                )
            else:
                return
        request_id = context.request_id.get()
        event = EventDraft(
            owner=Owner.user(principal.user_id),
            actor=EventActor("user", principal.user_id, "pat"),
            type="access.denied",
            payload={"operation": operation.value, "reason": error.code.value},
            scope_id=scope if root == personal_root else None,
            request_id=UUID(request_id) if request_id else None,
        )
        await self._store.record_access_denied(
            principal.tenant(), principal.token_id, event, self._clock.now()
        )
        raise error
