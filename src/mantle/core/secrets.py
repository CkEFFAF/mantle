"""Load and initialize the keys required by Mantle's identity features."""

import hashlib
import hmac
import os
import re
import secrets
import stat
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from pydantic import SecretBytes

KEY_NAMES = ("password_pepper", "token_hmac_key", "data_key")
KEY_BYTES = 32
DEVICE_CA_FILE = "device_ca.pem"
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
    return name in KEY_NAMES or name == DEVICE_CA_FILE or _VERSION.fullmatch(name) is not None


def check_secrets_directory(directory: Path) -> None:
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


def read_secret_file(
    path: Path,
    *,
    max_bytes: int,
    check_permissions: bool = True,
    init_command: str = "init-secrets",
) -> SecretBytes:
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
            value = stream.read(max_bytes)
    except FileNotFoundError:
        raise SecretError(f"{name} is missing. Run mantle-admin {init_command}.") from None
    except OSError:
        raise SecretError(f"Cannot read {name}.") from None
    return SecretBytes(value)


def read_key_file(path: Path, *, check_permissions: bool = True) -> SecretBytes:
    key = read_secret_file(path, max_bytes=KEY_BYTES + 1, check_permissions=check_permissions)
    if len(key.get_secret_value()) != KEY_BYTES:
        raise SecretError(f"{path.name} must contain exactly {KEY_BYTES} bytes.")
    return key


def _load_rings(directory: Path, names: tuple[str, ...]) -> dict[str, KeyRing]:

    check_secrets_directory(directory)
    active = {name: read_key_file(directory / name) for name in names}
    previous: dict[str, dict[str, SecretBytes]] = {name: {} for name in names}
    try:
        for path in directory.iterdir():
            match = _VERSION.fullmatch(path.name)
            if match and match["name"] in previous:
                previous[match["name"]][match["version"]] = read_key_file(path)
    except OSError:
        raise SecretError("Cannot list the secrets directory.") from None
    return {
        name: KeyRing(active=active[name], previous=MappingProxyType(previous[name]))
        for name in names
    }


def load_data_key(directory: Path) -> KeyRing:
    """Load only the data-encryption keys available to the worker."""
    return _load_rings(directory, ("data_key",))["data_key"]


def load_secrets(directory: Path) -> MantleSecrets:
    """Validate active keys and any versioned files retained for verification."""
    rings = _load_rings(directory, KEY_NAMES)
    return MantleSecrets(
        password_pepper=rings["password_pepper"],
        token_hmac_key=rings["token_hmac_key"],
        data_key=rings["data_key"],
    )


def install_secret_file(directory: Path, name: str, material: Callable[[], bytes]) -> bool:
    """Publish once without replacing an existing file or exposing partial contents."""
    target = directory / name
    if target.exists():
        return False
    try:
        fd, temporary = tempfile.mkstemp(dir=directory, prefix=f".{name}-")
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(material())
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


def prepare_secrets_directory(directory: Path) -> None:
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError:
        raise SecretError("Cannot create the secrets directory.") from None
    check_secrets_directory(directory)


def init_secrets(directory: Path) -> tuple[str, ...]:
    """Generate only missing keys and never publish a partly written file."""

    prepare_secrets_directory(directory)
    created = tuple(
        name
        for name in KEY_NAMES
        if install_secret_file(directory, name, lambda: secrets.token_bytes(KEY_BYTES))
    )
    load_secrets(directory)
    return created
