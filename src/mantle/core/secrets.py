"""Load and initialize the keys required by Mantle's identity features."""

import hashlib
import hmac
import os
import re
import secrets
import stat
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from pydantic import SecretBytes

KEY_NAMES = ("password_pepper", "token_hmac_key", "data_key")
KEY_BYTES = 32
_VERSION = re.compile(
    r"(?P<name>password_pepper|token_hmac_key|data_key)\.(?P<version>v[1-9][0-9]*)"
)


class SecretError(RuntimeError):
    """A safe explanation of why a required key is unusable."""


@dataclass(frozen=True, slots=True)
class KeyRing:
    """Only the active key is used to create new credentials or ciphertext."""

    active: SecretBytes
    previous: Mapping[str, SecretBytes]

    @property
    def active_id(self) -> str:
        return _key_id(self.active)

    def keys_by_id(self) -> Mapping[str, SecretBytes]:
        keys: dict[str, SecretBytes] = {}
        for key in (self.active, *self.previous.values()):
            key_id = _key_id(key)
            existing = keys.get(key_id)
            if existing is not None and not hmac.compare_digest(
                existing.get_secret_value(), key.get_secret_value()
            ):
                raise SecretError("The key ring contains an ambiguous key id.")
            keys[key_id] = key
        return MappingProxyType(keys)


def _key_id(key: SecretBytes) -> str:
    material = key.get_secret_value()
    if len(material) != KEY_BYTES:
        raise SecretError("Keys must contain exactly 32 bytes.")
    return hashlib.sha256(material).hexdigest()[:8]


@dataclass(frozen=True, slots=True)
class MantleSecrets:
    password_pepper: KeyRing
    token_hmac_key: KeyRing
    data_key: KeyRing


def is_secret_filename(name: str) -> bool:
    return name in KEY_NAMES or _VERSION.fullmatch(name) is not None


def _check_directory(directory: Path) -> None:
    try:
        mode = directory.lstat().st_mode
    except FileNotFoundError:
        raise SecretError("Secrets directory is missing. Run mantle-admin init-secrets.") from None
    except OSError:
        raise SecretError("Cannot inspect the secrets directory.") from None
    if not stat.S_ISDIR(mode):
        raise SecretError("The secrets path must be a directory, without a symbolic link.")
    if os.name == "posix" and mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise SecretError("The secrets directory must not be writable by its group or other users.")


def read_key_file(path: Path, *, check_permissions: bool = True) -> SecretBytes:
    """Read one bounded regular file, optionally checking its POSIX mode."""

    name = path.name
    flags = (
        os.O_RDONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise SecretError(f"{name} must be a regular file, without a symbolic link.")
        with os.fdopen(os.open(path, flags), "rb") as stream:
            mode = os.fstat(stream.fileno()).st_mode
            if not stat.S_ISREG(mode):
                raise SecretError(f"{name} must be a regular file.")
            if (
                check_permissions
                and os.name == "posix"
                and (not mode & stat.S_IRUSR or mode & (stat.S_IRWXG | stat.S_IRWXO))
            ):
                raise SecretError(f"{name} permissions must give access only to its owner.")
            value = stream.read(KEY_BYTES + 1)
    except FileNotFoundError:
        raise SecretError(f"{name} is missing. Run mantle-admin init-secrets.") from None
    except OSError:
        raise SecretError(f"Cannot read {name}.") from None
    if len(value) != KEY_BYTES:
        raise SecretError(f"{name} must contain exactly {KEY_BYTES} bytes.")
    return SecretBytes(value)


def load_secrets(directory: Path) -> MantleSecrets:
    """Validate active keys and any versioned files retained for verification."""

    _check_directory(directory)
    active = {name: read_key_file(directory / name) for name in KEY_NAMES}
    previous: dict[str, dict[str, SecretBytes]] = {name: {} for name in KEY_NAMES}
    try:
        for path in directory.iterdir():
            match = _VERSION.fullmatch(path.name)
            if match:
                previous[match["name"]][match["version"]] = read_key_file(path)
    except OSError:
        raise SecretError("Cannot list the secrets directory.") from None
    rings = {
        name: KeyRing(active=active[name], previous=MappingProxyType(previous[name]))
        for name in KEY_NAMES
    }
    return MantleSecrets(
        password_pepper=rings["password_pepper"],
        token_hmac_key=rings["token_hmac_key"],
        data_key=rings["data_key"],
    )


def _publish_key(directory: Path, name: str) -> bool:
    target = directory / name
    if target.exists():
        return False
    try:
        fd, temporary = tempfile.mkstemp(dir=directory, prefix=f".{name}-")
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(secrets.token_bytes(KEY_BYTES))
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, target)
            except FileExistsError:
                return False
        finally:
            os.unlink(temporary)
    except OSError:
        raise SecretError(f"Cannot initialize {name}.") from None
    return True


def init_secrets(directory: Path) -> tuple[str, ...]:
    """Generate only missing keys and never publish a partly written file."""

    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError:
        raise SecretError("Cannot create the secrets directory.") from None
    _check_directory(directory)
    created = tuple(name for name in KEY_NAMES if _publish_key(directory, name))
    load_secrets(directory)
    return created
