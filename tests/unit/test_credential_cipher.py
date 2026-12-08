import hashlib
from uuid import UUID

import pytest
from pydantic import SecretBytes

from mantle.auth.credential_cipher import CredentialCipher, CredentialDecryptionError
from mantle.core.secrets import KeyRing, SecretError

_OLD_KEY = b"o" * 32
_NEW_KEY = b"n" * 32
_CREDENTIAL = UUID(int=1)
_SECRET = b"example credential fixture"


def _cipher(active: bytes, *, previous: bytes | None = None) -> CredentialCipher:
    retained = {"v1": SecretBytes(previous)} if previous is not None else {}
    return CredentialCipher(KeyRing(SecretBytes(active), retained))


def test_encrypts_with_a_random_nonce_and_reopens_with_a_retained_key() -> None:
    before = _cipher(_OLD_KEY)
    first = before.encrypt(_CREDENTIAL, _SECRET)
    second = before.encrypt(_CREDENTIAL, _SECRET)
    assert first.key_id == hashlib.sha256(_OLD_KEY).hexdigest()[:8]
    assert first.ciphertext[:12] != second.ciphertext[:12]
    assert len(first.ciphertext) == 12 + len(_SECRET) + 16
    assert _SECRET not in first.ciphertext
    assert str(first.ciphertext) not in repr(first)
    current = _cipher(_NEW_KEY, previous=_OLD_KEY)
    assert current.decrypt(_CREDENTIAL, first.ciphertext, first.key_id) == _SECRET
    renewed = current.encrypt(_CREDENTIAL, _SECRET)
    assert renewed.key_id != first.key_id
    assert _cipher(_NEW_KEY).decrypt(_CREDENTIAL, renewed.ciphertext, renewed.key_id) == _SECRET


def test_wrong_id_unknown_key_tamper_and_truncation_raise_one_safe_error() -> None:
    cipher = _cipher(_NEW_KEY)
    result = cipher.encrypt(_CREDENTIAL, _SECRET)
    tampered = result.ciphertext[:-1] + bytes([result.ciphertext[-1] ^ 1])
    attempts = (
        (UUID(int=2), result.ciphertext, result.key_id),
        (_CREDENTIAL, result.ciphertext, "00000000"),
        (_CREDENTIAL, tampered, result.key_id),
        (_CREDENTIAL, b"truncated", result.key_id),
    )
    for credential_id, data, key_id in attempts:
        with pytest.raises(CredentialDecryptionError) as failure:
            cipher.decrypt(credential_id, data, key_id)
        assert str(failure.value) == "Credential data could not be authenticated"


def test_rejects_non_aes_256_material() -> None:
    with pytest.raises(SecretError, match="32 bytes"):
        _cipher(b"d" * 16)
