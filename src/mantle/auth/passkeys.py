"""Enroll, verify and remove WebAuthn credentials."""

import json
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
from hmac import compare_digest
from ipaddress import ip_address
from typing import cast
from urllib.parse import urlsplit
from uuid import UUID

from webauthn import (
    base64url_to_bytes,
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import (
    bytes_to_base64url,
    decode_credential_public_key,
    decoded_public_key_to_cryptography,
    parse_authentication_credential_json,
    parse_client_data_json,
    parse_registration_credential_json,
)
from webauthn.helpers.cose import COSEAlgorithmIdentifier
from webauthn.helpers.exceptions import InvalidJSONStructure, WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.secrets import KeyRing
from mantle.substrate.auth_protocol import (
    SESSION_ABSOLUTE,
    SESSION_IDLE,
    AuthStore,
    CredentialRecord,
    MfaResult,
    PasskeyAssertion,
    PasskeyChallenge,
    PasskeyPurpose,
    PasskeyStore,
    SessionRecord,
)

from .login import LoginRejected, LoginResult, deliver_login_notice, new_browser_notice
from .mail import Mailer, MailMessage
from .second_factor import new_recovery_codes
from .sessions import (
    RotatedSession,
    authentication_required,
    derive_csrf,
    new_secret,
    require_recent_session,
    rotate_browser_session,
    session_digest,
    step_up_required,
)
from .throttle import AttemptLimits, client_source

_CHALLENGE_TTL = timedelta(minutes=2)
_TIMEOUT_MS = int(_CHALLENGE_TTL.total_seconds() * 1000)
_ALGORITHMS = [COSEAlgorithmIdentifier.ECDSA_SHA_256, COSEAlgorithmIdentifier.EDDSA]
_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


@dataclass(frozen=True, slots=True)
class RelyingParty:
    rp_id: str
    origin: str

    @classmethod
    def from_public_url(cls, public_url: str | None) -> "RelyingParty | None":
        if public_url is None:
            return None
        url = urlsplit(public_url)
        if url.hostname is None:
            return None
        try:
            hostname = url.hostname.encode("idna").decode("ascii").lower()
        except UnicodeError:
            return None
        if len(hostname) > 253 or not all(
            _DNS_LABEL.fullmatch(label) for label in hostname.split(".")
        ):
            return None
        try:
            ip_address(hostname)
        except ValueError:
            pass
        else:
            return None
        if url.scheme != "https" and (url.scheme, hostname) != ("http", "localhost"):
            return None
        default_port = 443 if url.scheme == "https" else 80
        authority = hostname if url.port in (None, default_port) else f"{hostname}:{url.port}"
        return cls(hostname, f"{url.scheme}://{authority}")


@dataclass(frozen=True, slots=True)
class PasskeyOptions:
    challenge_id: UUID
    public_key: JsonObject = field(repr=False)


@dataclass(frozen=True, slots=True)
class EnrolledPasskey:
    id: UUID
    session: RotatedSession
    recovery_codes: tuple[str, ...] | None = field(repr=False)


def _rejected() -> MantleError:
    return MantleError(ErrorCode.UNAUTHENTICATED, "Authentication failed", status_code=401)


def _manage_result(result: MfaResult) -> None:
    match result:
        case "done":
            return
        case "step_up_required":
            raise step_up_required()
        case "already_exists":
            raise MantleError(
                ErrorCode.ALREADY_EXISTS, "Passkey is already registered", status_code=409
            )
        case "not_found":
            raise MantleError(ErrorCode.NOT_FOUND, "Passkey was not found", status_code=404)
        case "required":
            raise MantleError(
                ErrorCode.FORBIDDEN, "At least one second factor is required", status_code=403
            )
        case _:
            raise authentication_required()


def _verified_challenge(expected_hash: bytes | None, client_json: bytes) -> bytes:
    client = parse_client_data_json(client_json)
    if (
        expected_hash is None
        or client.cross_origin
        or not compare_digest(sha256(client.challenge).digest(), expected_hash)
    ):
        raise InvalidJSONStructure("WebAuthn challenge was not accepted")
    return client.challenge


class PasskeyService:
    def __init__(
        self,
        auth: AuthStore,
        store: PasskeyStore,
        relying_party: RelyingParty | None,
        tokens: KeyRing,
        clock: Clock,
        ids: IdSource,
        *,
        mailer: Mailer | None = None,
    ) -> None:
        self._auth = auth
        self._store = store
        self._rp = relying_party
        self._tokens = tokens
        self._clock = clock
        self._ids = ids
        self._mailer = mailer
        self._limits = AttemptLimits(
            auth, tokens, family="passkey", message="Too many passkey attempts"
        )

    def _relying_party(self) -> RelyingParty:
        if self._rp is None:
            raise MantleError(
                ErrorCode.SERVICE_UNAVAILABLE, "Passkeys are unavailable", status_code=503
            )
        return self._rp

    async def _check_limit(
        self, scope: str, client_ip: str | None, now: datetime, *, user_id: UUID | None = None
    ) -> None:
        source = client_source(client_ip)
        await self._limits.check(scope + "-ip", source.encode(), now, minutes=15, limit=50)
        if user_id is not None:
            await self._limits.check(scope + "-account", user_id.bytes, now, minutes=5, limit=5)

    async def _new_challenge(
        self, purpose: PasskeyPurpose, binding: bytes, now: datetime
    ) -> tuple[UUID, bytes]:
        raw = secrets.token_bytes(32)
        challenge = PasskeyChallenge(
            self._ids(), purpose, sha256(raw).digest(), binding, now + _CHALLENGE_TTL
        )
        await self._store.issue_passkey_challenge(challenge, now)
        return challenge.id, raw

    async def begin_enrollment(
        self, session: SessionRecord, client_ip: str | None
    ) -> PasskeyOptions:
        now = self._clock.now()
        require_recent_session(session, now)
        rp = self._relying_party()
        await self._check_limit("enroll-options", client_ip, now, user_id=session.user_id)
        user = await self._auth.user_by_id(session.user_id)
        if user is None or user.status != "active":
            raise authentication_required()
        exclusions = [
            PublicKeyCredentialDescriptor(id=base64url_to_bytes(external_id))
            for row in await self._auth.credentials(user.id, "passkey")
            if row.confirmed_at is not None
            and isinstance(external_id := row.public_data.get("credential_id"), str)
        ]
        challenge_id, challenge = await self._new_challenge("enroll", session.token_hash, now)
        options = generate_registration_options(
            rp_id=rp.rp_id,
            rp_name="Mantle",
            user_name=user.username,
            user_id=user.id.bytes,
            challenge=challenge,
            timeout=_TIMEOUT_MS,
            exclude_credentials=exclusions,
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.REQUIRED,
                require_resident_key=True,
                user_verification=UserVerificationRequirement.REQUIRED,
            ),
            supported_pub_key_algs=_ALGORITHMS,
        )
        return PasskeyOptions(challenge_id, cast(JsonObject, json.loads(options_to_json(options))))

    async def finish_enrollment(
        self,
        session: SessionRecord,
        challenge_id: UUID,
        credential: JsonObject,
        label: str | None,
        client_ip: str | None,
    ) -> EnrolledPasskey:
        now = self._clock.now()
        require_recent_session(session, now)
        rp = self._relying_party()
        await self._check_limit("enroll-verify", client_ip, now, user_id=session.user_id)
        expected = await self._store.take_passkey_challenge(
            challenge_id, "enroll", session.token_hash, now
        )
        try:
            parsed = parse_registration_credential_json(credential)
            verified = verify_registration_response(
                credential=parsed,
                expected_challenge=_verified_challenge(expected, parsed.response.client_data_json),
                expected_rp_id=rp.rp_id,
                expected_origin=rp.origin,
                require_user_verification=True,
                supported_pub_key_algs=_ALGORITHMS,
            )
            decoded = decode_credential_public_key(verified.credential_public_key)
            decoded_public_key_to_cryptography(decoded)
            if not (
                0 < len(verified.credential_id) <= 1023
                and compare_digest(verified.credential_id, parsed.raw_id)
            ):
                raise InvalidJSONStructure("Invalid passkey credential id")
        except (WebAuthnException, TypeError, ValueError, OverflowError):
            raise MantleError(
                ErrorCode.VALIDATION_FAILED, "Passkey registration failed", status_code=422
            ) from None

        now = self._clock.now()
        row = CredentialRecord(
            self._ids(),
            session.user_id,
            "passkey",
            now,
            label=label,
            public_data={
                "credential_id": bytes_to_base64url(verified.credential_id),
                "public_key": bytes_to_base64url(verified.credential_public_key),
                "sign_count": verified.sign_count,
            },
            confirmed_at=now,
        )
        replacement = rotate_browser_session(
            session, self._ids(), now, step_up_at=now, csrf_key=self._tokens.active
        )
        records, codes = new_recovery_codes(session.user_id, now, self._tokens, self._ids)
        status, issued_codes = await self._store.add_passkey(
            session.id, replacement.record, row, records
        )
        _manage_result(status)
        return EnrolledPasskey(row.id, replacement, codes if issued_codes else None)

    async def remove(self, session: SessionRecord, passkey_id: UUID) -> RotatedSession:
        now = self._clock.now()
        require_recent_session(session, now)
        replacement = rotate_browser_session(
            session, self._ids(), now, step_up_at=session.step_up_at, csrf_key=self._tokens.active
        )
        _manage_result(await self._store.remove_passkey(session.id, replacement.record, passkey_id))
        return replacement

    async def login_options(self, binding: bytes, client_ip: str | None) -> PasskeyOptions:
        rp = self._relying_party()
        now = self._clock.now()
        await self._check_limit("login-options", client_ip, now)
        challenge_id, challenge = await self._new_challenge("login", binding, now)
        options = generate_authentication_options(
            rp_id=rp.rp_id,
            challenge=challenge,
            timeout=_TIMEOUT_MS,
            user_verification=UserVerificationRequirement.REQUIRED,
        )
        return PasskeyOptions(challenge_id, cast(JsonObject, json.loads(options_to_json(options))))

    async def login(
        self,
        challenge_id: UUID,
        credential: JsonObject,
        binding: bytes | None,
        client_ip: str | None,
        user_agent: str | None,
        previous_token: str | None,
    ) -> LoginResult:
        rp = self._relying_party()
        now = self._clock.now()
        await self._check_limit("login-verify", client_ip, now)
        if binding is None or client_ip is None:
            raise _rejected()
        expected = await self._store.take_passkey_challenge(challenge_id, "login", binding, now)
        if expected is None:
            raise _rejected()
        try:
            parsed = parse_authentication_credential_json(credential)
            challenge = _verified_challenge(expected, parsed.response.client_data_json)
            row = await self._store.passkey_by_external_id(bytes_to_base64url(parsed.raw_id))
            if (
                row is None
                or parsed.response.user_handle is None
                or not compare_digest(parsed.response.user_handle, row.user_id.bytes)
                or not isinstance(public_key := row.public_data.get("public_key"), str)
            ):
                raise _rejected()
            verified = verify_authentication_response(
                credential=parsed,
                expected_challenge=challenge,
                expected_rp_id=rp.rp_id,
                expected_origin=rp.origin,
                credential_public_key=base64url_to_bytes(public_key),
                # Compare to the locked counter only after the library has verified the signature.
                credential_current_sign_count=0,
                require_user_verification=True,
            )
        except (WebAuthnException, TypeError, ValueError, OverflowError):
            raise _rejected() from None

        now = self._clock.now()
        token, token_hash = new_secret()
        csrf, csrf_hash = derive_csrf(token_hash, self._tokens.active)
        agent = "".join(
            character for character in (user_agent or "")[:512] if character.isprintable()
        )
        session = SessionRecord(
            self._ids(),
            row.user_id,
            token_hash,
            csrf_hash,
            now,
            now,
            now + SESSION_IDLE,
            now + SESSION_ABSOLUTE,
            step_up_at=now,
            user_agent=agent or None,
            client_ip=ip_address(client_ip),
            browser_binding_hash=binding,
        )
        commit = await self._store.finish_passkey_login(
            PasskeyAssertion(row, verified.new_sign_count), session, session_digest(previous_token)
        )
        if commit.status == "counter_rejected" and commit.contact and self._mailer is not None:
            raise LoginRejected(
                _rejected(),
                MailMessage(
                    commit.contact,
                    "Mantle rejected a passkey sign-in",
                    "A passkey returned an unexpected signature counter. "
                    "Mantle rejected the sign-in. Review your registered credentials.",
                ),
            )
        if commit.status != "created":
            raise _rejected()
        notice = (
            new_browser_notice(commit.contact)
            if commit.contact and self._mailer is not None
            else None
        )
        return LoginResult(session, token, csrf, notice)

    async def deliver(self, notice: MailMessage) -> None:
        await deliver_login_notice(self._mailer, notice)
