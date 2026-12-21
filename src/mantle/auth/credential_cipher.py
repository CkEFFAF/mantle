"""Authenticated encryption for secret credential data."""

import secrets
from dataclasses import dataclass, field
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from mantle.core.secrets import KeyRing

_NONCE_BYTES = 12
_TAG_BYTES = 16


class CredentialDecryptionError(ValueError):
    """A credential's encrypted data could not be authenticated."""


@dataclass(frozen=True, slots=True)
class EncryptedCredential:
    key_id: str
    ciphertext: bytes = field(repr=False)


class CredentialCipher:
    def __init__(self, ring: KeyRing) -> None:
        self._active_id = ring.active_id
        self._ciphers = {
            key_id: AESGCM(key.get_secret_value()) for key_id, key in ring.keys_by_id().items()
        }

    def encrypt(
        self, credential_id: UUID, data: bytes, *, context: bytes = b""
    ) -> EncryptedCredential:
        nonce = secrets.token_bytes(_NONCE_BYTES)
        ciphertext = self._ciphers[self._active_id].encrypt(
            nonce, data, credential_id.bytes + context
        )
        return EncryptedCredential(self._active_id, nonce + ciphertext)

    def decrypt(
        self, credential_id: UUID, ciphertext: bytes, key_id: str, *, context: bytes = b""
    ) -> bytes:
        cipher = self._ciphers.get(key_id)
        if cipher is None or len(ciphertext) < _NONCE_BYTES + _TAG_BYTES:
            raise CredentialDecryptionError("Credential data could not be authenticated")
        try:
            return cipher.decrypt(
                ciphertext[:_NONCE_BYTES], ciphertext[_NONCE_BYTES:], credential_id.bytes + context
            )
        except InvalidTag:
            raise CredentialDecryptionError("Credential data could not be authenticated") from None
