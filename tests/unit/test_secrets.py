import os
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from mantle.core.secrets import (
    KEY_BYTES,
    KEY_NAMES,
    SecretError,
    init_secrets,
    load_data_key,
    load_secrets,
    read_key_file,
)


def test_initialization_only_creates_missing_keys(tmp_path: Path) -> None:
    directory = tmp_path / "keys"
    assert init_secrets(directory) == KEY_NAMES
    initial = {name: (directory / name).read_bytes() for name in KEY_NAMES}
    assert all(len(value) == KEY_BYTES for value in initial.values())
    assert len(set(initial.values())) == len(KEY_NAMES)

    (directory / "data_key").unlink()
    assert init_secrets(directory) == ("data_key",)
    assert {name: (directory / name).read_bytes() for name in KEY_NAMES[:-1]} == {
        name: initial[name] for name in KEY_NAMES[:-1]
    }
    assert init_secrets(directory) == ()


def test_concurrent_initialization_publishes_each_complete_key_once(tmp_path: Path) -> None:
    directory = tmp_path / "keys"
    with ThreadPoolExecutor(max_workers=4) as executor:
        created = list(executor.map(init_secrets, [directory] * 8))

    assert sorted(name for names in created for name in names) == sorted(KEY_NAMES)
    assert sorted(path.name for path in directory.iterdir()) == sorted(KEY_NAMES)
    assert all((directory / name).stat().st_size == KEY_BYTES for name in KEY_NAMES)


def test_versioned_keys_are_read_separately_from_the_active_key(tmp_path: Path) -> None:
    init_secrets(tmp_path)
    previous = tmp_path / "token_hmac_key.v1"
    previous.write_bytes(b"x" * KEY_BYTES)
    previous.chmod(0o600)

    secrets = load_secrets(tmp_path)
    assert secrets.token_hmac_key.previous["v1"].get_secret_value() == b"x" * KEY_BYTES
    assert (
        secrets.token_hmac_key.active.get_secret_value()
        == (tmp_path / "token_hmac_key").read_bytes()
    )
    assert ("x" * KEY_BYTES) not in repr(secrets)


@pytest.mark.parametrize("length", [5, 33])
def test_invalid_length_fails_without_exposing_key_bytes(tmp_path: Path, length: int) -> None:
    init_secrets(tmp_path)
    (tmp_path / "data_key").write_bytes(b"!" * length)

    with pytest.raises(SecretError, match="data_key must contain exactly 32 bytes") as exc:
        load_secrets(tmp_path)

    assert ("!" * length) not in str(exc.value)
    with pytest.raises(SecretError, match="data_key must contain exactly 32 bytes"):
        init_secrets(tmp_path)
    assert (tmp_path / "data_key").read_bytes() == b"!" * length


def test_missing_key_fails_even_with_a_previous_version(tmp_path: Path) -> None:
    init_secrets(tmp_path)
    (tmp_path / "password_pepper").rename(tmp_path / "password_pepper.v1")

    with pytest.raises(SecretError, match="password_pepper is missing"):
        load_secrets(tmp_path)


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_keys_are_private_and_overly_broad_permissions_fail(tmp_path: Path) -> None:
    directory = tmp_path / "keys"
    init_secrets(directory)
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    for name in KEY_NAMES:
        assert stat.S_IMODE((directory / name).stat().st_mode) == 0o600

    (directory / "data_key").chmod(0o640)
    with pytest.raises(SecretError, match="data_key permissions"):
        load_secrets(directory)


def test_mounted_key_reader_still_rejects_nonregular_files(tmp_path: Path) -> None:
    invalid = tmp_path / "data_key"
    invalid.mkdir()

    with pytest.raises(SecretError, match="data_key must be a regular file"):
        read_key_file(invalid, check_permissions=False)


@pytest.mark.skipif(os.name != "posix", reason="POSIX named pipes")
def test_mounted_key_reader_does_not_open_a_named_pipe(tmp_path: Path) -> None:
    invalid = tmp_path / "data_key"
    os.mkfifo(invalid)

    with pytest.raises(SecretError, match="data_key must be a regular file"):
        read_key_file(invalid, check_permissions=False)


def test_worker_can_load_data_key_without_auth_secrets(tmp_path: Path) -> None:
    for name, byte in (("data_key", b"k"), ("data_key.v1", b"p")):
        path = tmp_path / name
        path.write_bytes(byte * KEY_BYTES)
        path.chmod(0o600)
    ring = load_data_key(tmp_path)
    assert ring.active.get_secret_value() == b"k" * KEY_BYTES
    assert ring.previous["v1"].get_secret_value() == b"p" * KEY_BYTES
    with pytest.raises(SecretError):
        load_secrets(tmp_path)
