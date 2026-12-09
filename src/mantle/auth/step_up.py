"""Reconfirm a browser session before sensitive account operations."""

from pydantic import SecretStr

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.core.secrets import KeyRing
from mantle.substrate.auth_protocol import AuthStore, MfaStore, SessionRecord, StepUpProof

from .passwords import PasswordHasher
from .second_factor import SecondFactors
from .sessions import RotatedSession, authentication_required, rotate_browser_session
from .throttle import AttemptLimits, client_source


def _rejected() -> MantleError:
    return MantleError(ErrorCode.UNAUTHENTICATED, "Authentication failed", status_code=401)


class StepUpService:
    def __init__(
        self,
        auth: AuthStore,
        store: MfaStore,
        passwords: PasswordHasher,
        factors: SecondFactors,
        keys: KeyRing,
        clock: Clock,
        ids: IdSource,
    ) -> None:
        self._auth = auth
        self._store = store
        self._passwords = passwords
        self._factors = factors
        self._keys = keys
        self._clock = clock
        self._ids = ids
        self._limits = AttemptLimits(
            auth, keys, family="step-up", message="Too many confirmation attempts"
        )

    async def confirm(
        self,
        session: SessionRecord,
        password: SecretStr | None,
        code: SecretStr | None,
        client_ip: str | None,
    ) -> RotatedSession:
        now = self._clock.now()
        if session.mfa_pending or not session.active_at(now):
            raise authentication_required()
        if (password is None) == (code is None):
            raise MantleError(
                ErrorCode.VALIDATION_FAILED, "Provide one credential", status_code=422
            )
        source = client_source(client_ip)
        await self._limits.check("ip", source.encode(), now, minutes=15, limit=50)
        await self._limits.check("account", session.user_id.bytes, now, minutes=5, limit=5)
        user = await self._auth.user_by_id(session.user_id)
        if user is None or user.status != "active":
            raise _rejected()
        proof: StepUpProof
        if password is not None:
            verified = await self._passwords.verify(password.get_secret_value(), user.password_hash)
            if not verified.verified:
                raise _rejected()
            proof = user
        else:
            assert code is not None
            if not user.mfa_enabled:
                raise _rejected()
            factor = await self._factors.verify(user.id, code.get_secret_value(), now)
            if factor is None:
                raise _rejected()
            proof = factor
        now = self._clock.now()
        rotated = rotate_browser_session(
            session, self._ids(), now, step_up_at=now, csrf_key=self._keys.active
        )
        if not await self._store.step_up(session.id, rotated.record, proof):
            raise _rejected()
        return rotated
