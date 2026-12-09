"""Validate authentication codes before writing their single-use state."""

import re
import secrets
from base64 import b32encode
from datetime import datetime
from hmac import compare_digest, digest
from uuid import UUID

from mantle.core.protocol import IdSource
from mantle.core.secrets import KeyRing
from mantle.substrate.auth_protocol import (
    TOTP_INTERVAL,
    AuthStore,
    CredentialRecord,
    SecondFactorUse,
)

from .credential_cipher import CredentialCipher, CredentialDecryptionError

_TOTP = re.compile(r"[0-9]{6}")
_RECOVERY = re.compile(r"[A-Z2-7]{5}-?[A-Z2-7]{5}")
MFA_METHODS = ("totp", "recovery_code")


def totp_code(seed: bytes, step: int) -> str:
    """Calculate the six-digit RFC 6238 code for one 30-second step."""
    signed = digest(seed, step.to_bytes(8, "big"), "sha1")
    offset = signed[-1] & 0x0F
    value = int.from_bytes(signed[offset : offset + 4], "big") & 0x7FFFFFFF
    return f"{value % 1_000_000:06d}"


def new_recovery_codes(
    user_id: UUID, now: datetime, tokens: KeyRing, ids: IdSource
) -> tuple[tuple[CredentialRecord, ...], tuple[str, ...]]:
    key = tokens.active.get_secret_value()
    codes: dict[str, None] = {}
    while len(codes) < 10:
        codes[b32encode(secrets.token_bytes(7)).decode("ascii")[:10]] = None
    records = tuple(
        CredentialRecord(
            ids(),
            user_id,
            "recovery_code",
            now,
            secret=digest(key, code.encode("ascii"), "sha256"),
            key_version=tokens.active_id,
            confirmed_at=now,
        )
        for code in codes
    )
    return records, tuple(code[:5] + "-" + code[5:] for code in codes)


class SecondFactors:
    def __init__(self, auth: AuthStore, cipher: CredentialCipher, token_keys: KeyRing) -> None:
        self._auth = auth
        self._cipher = cipher
        self._keys = token_keys.keys_by_id()

    async def verify(self, user_id: UUID, code: str, now: datetime) -> SecondFactorUse | None:
        if _TOTP.fullmatch(code):
            return await self._verify_totp(user_id, code, now)
        normalized = code.strip().upper()
        if _RECOVERY.fullmatch(normalized):
            return await self._verify_recovery(user_id, normalized.replace("-", ""))
        return None

    async def _verify_totp(self, user_id: UUID, code: str, now: datetime) -> SecondFactorUse | None:
        for credential in await self._auth.credentials(user_id, "totp"):
            if credential.confirmed_at is None:
                continue
            step = self.totp_step(credential, code, now)
            if step is None:
                continue
            proof = SecondFactorUse(credential, step)
            if proof.updates(credential, now) is not None:
                return proof
        return None

    def totp_step(self, credential: CredentialRecord, code: str, now: datetime) -> int | None:
        if (
            credential.kind != "totp"
            or credential.secret is None
            or not credential.key_version
            or _TOTP.fullmatch(code) is None
        ):
            return None
        try:
            seed = self._cipher.decrypt(credential.id, credential.secret, credential.key_version)
        except CredentialDecryptionError:
            return None
        if len(seed) != 20:
            return None
        step = int(now.timestamp()) // TOTP_INTERVAL
        return next(
            (
                candidate
                for candidate in (step + 1, step, step - 1)
                if candidate >= 0 and compare_digest(totp_code(seed, candidate), code)
            ),
            None,
        )

    async def _verify_recovery(self, user_id: UUID, normalized: str) -> SecondFactorUse | None:
        candidate = normalized.encode("ascii")
        for credential in await self._auth.credentials(user_id, "recovery_code"):
            if (
                credential.used_at is not None
                or credential.secret is None
                or credential.key_version is None
            ):
                continue
            key = self._keys.get(credential.key_version)
            if key is not None and compare_digest(
                digest(key.get_secret_value(), candidate, "sha256"), credential.secret
            ):
                return SecondFactorUse(credential)
        return None
