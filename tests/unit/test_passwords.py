import asyncio
import hashlib
import threading
from importlib.resources import files

import pytest
from argon2 import PasswordHasher as Argon2Hasher
from pydantic import SecretBytes, ValidationError

from mantle.auth.passwords import InvalidPassword, PasswordHasher, PasswordVerification
from mantle.core.secrets import KeyRing, SecretError
from mantle.core.settings import PasswordKdfSettings, Settings

_KEY = b"t" * 32
_OLD_KEY = b"k" * 32
_KDF = PasswordKdfSettings(time_cost=1, memory_cost_kib=8)
_PASSWORD = "Bamboo and stars 649!"


def _service(
    *,
    key: bytes = _KEY,
    previous: bytes | None = None,
    settings: PasswordKdfSettings = _KDF,
    denylist: frozenset[str] = frozenset(),
) -> PasswordHasher:
    retained = {"v1": SecretBytes(previous)} if previous is not None else {}
    return PasswordHasher(KeyRing(SecretBytes(key), retained), settings, denied_prefixes=denylist)


async def test_password_hash_has_a_random_salt_and_normalizes_unicode() -> None:
    service = _service()
    original = "ｂamboo and stars 649!"
    first = await service.hash_new(original, username="member", email="contact@example.invalid")
    second = await service.hash_new(original, username="member", email="contact@example.invalid")
    assert first.startswith(f"$mantle$v2${hashlib.sha256(_KEY).hexdigest()[:8]}$$argon2id$")
    assert first != second
    # Independently calculated PBKDF2-HMAC-SHA256 vector for the normalized fixture.
    material = bytes.fromhex("8083d1cb57c2b990a1fc8b12ac70b8ea4426e429fa0cbfbf6f55bd5f65ed82b1")
    assert Argon2Hasher().verify(first.split("$", 4)[4], material)
    assert await service.verify("bamboo and stars 649!", first) == PasswordVerification(True)
    assert await service.verify(_PASSWORD, first) == PasswordVerification(False)


@pytest.mark.parametrize(
    "candidate, text",
    [
        ("too short", "10–1024"),
        ("x" * 1025, "10–1024"),
        ("valid length \ud800", "valid Unicode"),
        ("include ＭＥＭＢＥＲ here", "account identifiers"),
        ("include CONTACT here", "account identifiers"),
    ],
)
async def test_candidate_policy_rejects_invalid_values(candidate: str, text: str) -> None:
    with pytest.raises(InvalidPassword, match=text) as raised:
        await _service().hash_new(candidate, username="member", email="contact@example.invalid")
    assert candidate not in str(raised.value)


async def test_denylist_rejects_only_new_passwords_and_uses_normalized_input() -> None:
    prefix = hashlib.scrypt(
        _PASSWORD.encode(), salt=b"Mantle password denylist v1", n=4096, r=8, p=1, dklen=8
    ).hex()
    stricter = _service(denylist=frozenset({prefix}))
    historic = await _service().hash_new(_PASSWORD, username="other", email="other@test.invalid")
    with pytest.raises(InvalidPassword, match="denylist"):
        await stricter.hash_new(
            "Ｂamboo and stars 649!", username="other", email="other@test.invalid"
        )
    assert await stricter.verify(_PASSWORD, historic) == PasswordVerification(True)


def test_bundled_denylist_has_the_verified_eligible_corpus() -> None:
    rows = (
        files("mantle.auth")
        .joinpath("data", "common-passwords.txt")
        .read_text("ascii")
        .splitlines()
    )
    content = ("\n".join(rows) + "\n").encode("ascii")
    assert len(rows) == len(set(rows)) == 10_000
    assert all(len(row) == 16 and int(row, 16) >= 0 for row in rows)
    assert (
        hashlib.sha256(content).hexdigest()
        == "3110d1086694d14cbfbf45cd6e167cb634546ab98303d48b2d97938ce03fc73d"
    )


@pytest.mark.parametrize("rotate_pepper", [False, True])
async def test_old_cost_or_pepper_produces_a_replacement_hash(rotate_pepper: bool) -> None:
    before = _service(key=_OLD_KEY if rotate_pepper else _KEY)
    latest = _service(
        previous=_OLD_KEY if rotate_pepper else None,
        settings=PasswordKdfSettings(time_cost=2 if not rotate_pepper else 1, memory_cost_kib=8),
    )
    stored = await before.hash_new(_PASSWORD, username="member", email="contact@example.invalid")
    result = await latest.verify(_PASSWORD, stored)
    assert result.verified and result.replacement_hash is not None
    assert result.replacement_hash not in repr(result)
    assert await latest.verify(_PASSWORD, result.replacement_hash) == PasswordVerification(True)
    assert await latest.verify("A different password", stored) == PasswordVerification(False)


async def test_unknown_or_corrupt_hashes_take_the_dummy_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current = _service()
    foreign = await _service(key=_OLD_KEY).hash_new(
        _PASSWORD, username="member", email="contact@example.invalid"
    )
    own = await current.hash_new(_PASSWORD, username="member", email="contact@example.invalid")
    seen: list[str] = []
    original = Argon2Hasher.verify

    def spy(hasher: Argon2Hasher, stored_hash: str, candidate: bytes) -> bool:
        seen.append(stored_hash)
        return original(hasher, stored_hash, candidate)

    monkeypatch.setattr(Argon2Hasher, "verify", spy)
    candidates = (
        None,
        foreign,
        own.replace("m=8,", "m=999999,"),
        own.replace("$mantle$v2$", "$mantle$v1$"),
        own[:-1] + "B",
        "malformed",
    )
    for stored in candidates:
        assert await current.verify(_PASSWORD, stored) == PasswordVerification(False)
    assert len(seen) == len(candidates)
    assert len(set(seen)) == 1
    assert "$argon2id$v=19$m=8,t=1,p=1$" in seen[0]


async def test_cancelled_job_keeps_its_slot_until_the_native_work_finishes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service(settings=PasswordKdfSettings(time_cost=1, memory_cost_kib=8, concurrency=1))
    first_entered, unblock, second_entered = (threading.Event() for _ in range(3))
    original = PasswordHasher._encode_new

    def block_first(hasher: PasswordHasher, candidate: bytes) -> str:
        if not first_entered.is_set():
            first_entered.set()
            assert unblock.wait(timeout=3)
        else:
            second_entered.set()
        return original(hasher, candidate)

    monkeypatch.setattr(PasswordHasher, "_encode_new", block_first)
    first = asyncio.create_task(
        service.hash_new(_PASSWORD, username="member", email="contact@example.invalid")
    )
    second: asyncio.Task[str] | None = None
    try:
        assert await asyncio.to_thread(first_entered.wait, 2)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        second = asyncio.create_task(
            service.hash_new(_PASSWORD, username="member", email="contact@example.invalid")
        )
        assert not await asyncio.to_thread(second_entered.wait, 0.08)
    finally:
        unblock.set()
    assert second is not None
    assert await asyncio.wait_for(second, timeout=2)
    assert second_entered.is_set()


def test_configuration_and_ambiguous_pepper_ids_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MANTLE_PASSWORD_KDF", '{"concurrency":2,"parallelism":3}')
    assert Settings().password_kdf.parallelism == 3
    with pytest.raises(ValidationError, match="lane"):
        PasswordKdfSettings(memory_cost_kib=8, parallelism=2)
    monkeypatch.setattr("mantle.core.secrets._key_id", lambda _: "00000000")
    with pytest.raises(SecretError, match="ambiguous"):
        _service(previous=_OLD_KEY)
