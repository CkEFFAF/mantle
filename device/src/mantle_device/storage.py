"""Persist only public connection data alongside platform-protected key references."""

import base64
import hmac
import os
import secrets
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from uuid import UUID

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .errors import AlreadyRunning, DeviceError

_KEYRING = "mantle-device"
type KeyBackend = Literal["keyring", "file", "dpapi"]


class KeyRef(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    backend: KeyBackend


class PreviousCredential(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    key: KeyRef
    certificate_pem: str


class Enrollment(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    device_id: UUID
    server: str
    device_endpoint: str
    certificate_pem: str
    ca_pem: str
    key: KeyRef
    previous: PreviousCredential | None = None
    tls_ca_file: Path | None = None
    excluded: tuple[str, ...] = ()


def atomic_write(path: Path, value: bytes) -> None:
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-")
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(value)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def prepare_directory(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    mode = directory.lstat().st_mode
    if not stat.S_ISDIR(mode) or (os.name == "posix" and mode & 0o077):
        raise DeviceError("The device directory must be accessible only to its owner")


def _read(path: Path, maximum: int) -> bytes:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    if not stat.S_ISREG(path.lstat().st_mode):
        raise DeviceError("A device configuration file is invalid")
    with os.fdopen(os.open(path, flags), "rb") as source:
        mode = os.fstat(source.fileno()).st_mode
        if not stat.S_ISREG(mode) or (os.name == "posix" and mode & 0o077):
            raise DeviceError("Device configuration files must be accessible only to their owner")
        value = source.read(maximum + 1)
    if len(value) > maximum:
        raise DeviceError("A device configuration file exceeds its maximum size")
    return value


def _dpapi(value: bytes, *, protect: bool) -> bytes:
    if os.name != "nt":
        raise DeviceError("A Windows device key can only be opened on its original system")
    import pywintypes
    import win32crypt

    try:
        if protect:
            return win32crypt.CryptProtectData(value, "Mantle device", None, None, None, 1)
        return win32crypt.CryptUnprotectData(value, None, None, None, 1)[1]
    except pywintypes.error:
        raise DeviceError("Windows could not protect or open the device key") from None


class Vault:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def store(self, key: Ed25519PrivateKey) -> KeyRef:
        import keyring
        from keyring.errors import KeyringError

        key_id = secrets.token_hex(16)
        material = key.private_bytes_raw()
        encoded = base64.b64encode(material).decode("ascii")
        try:
            keyring.set_password(_KEYRING, key_id, encoded)
            saved = keyring.get_password(_KEYRING, key_id)
            if saved is None or not hmac.compare_digest(saved, encoded):
                raise KeyringError("The configured system vault did not accept the key")
        except (KeyringError, OSError):
            prepare_directory(self.directory)
            if os.name == "nt":
                protected = _dpapi(material, protect=True)
                atomic_write(self.directory / f"{key_id}.key", protected)
                return KeyRef(id=key_id, backend="dpapi")
            atomic_write(self.directory / f"{key_id}.key", material)
            return KeyRef(id=key_id, backend="file")
        return KeyRef(id=key_id, backend="keyring")

    @staticmethod
    def _load_keyring(ref: KeyRef) -> bytes:
        # Loading a file or DPAPI credential doesn't need the keyring backends.
        import keyring
        from keyring.errors import KeyringError

        try:
            value = keyring.get_password(_KEYRING, ref.id)
        except KeyringError:
            raise DeviceError("The device key could not be opened") from None
        if value is None:
            raise DeviceError("The device key is missing from the system key store")
        return base64.b64decode(value, validate=True)

    def load(self, ref: KeyRef) -> Ed25519PrivateKey:
        try:
            if ref.backend == "keyring":
                material = self._load_keyring(ref)
            else:
                material = _read(self.directory / f"{ref.id}.key", 4096)
                if ref.backend == "dpapi":
                    material = _dpapi(material, protect=False)
            return Ed25519PrivateKey.from_private_bytes(material)
        except (OSError, ValueError):
            raise DeviceError("The device key could not be opened") from None

    def delete(self, ref: KeyRef) -> None:
        if ref.backend == "keyring":
            import keyring
            from keyring.errors import KeyringError

            try:
                if keyring.get_password(_KEYRING, ref.id) is not None:
                    keyring.delete_password(_KEYRING, ref.id)
            except (KeyringError, OSError):
                raise DeviceError(
                    "The device key could not be removed from the system key store"
                ) from None
        else:
            (self.directory / f"{ref.id}.key").unlink(missing_ok=True)


class Configuration:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.path = directory / "enrollment.json"
        self.vault = Vault(directory)

    def load(self) -> Enrollment:
        try:
            return Enrollment.model_validate_json(_read(self.path, 32768))
        except FileNotFoundError:
            raise DeviceError("This device has not been enrolled") from None
        except (OSError, ValidationError):
            raise DeviceError("The device enrollment could not be read") from None

    def save(self, enrollment: Enrollment) -> None:
        prepare_directory(self.directory)
        atomic_write(self.path, enrollment.model_dump_json().encode("utf-8"))

    def forget(self) -> None:
        if not self.path.exists():
            return
        current = self.load()
        if current.previous is not None:
            self.vault.delete(current.previous.key)
        self.vault.delete(current.key)
        self.path.unlink()
        (self.directory / "connection.json").unlink(missing_ok=True)
        (self.directory / "sdk.key").unlink(missing_ok=True)

    @contextmanager
    def running(self):
        prepare_directory(self.directory)
        lock_path = self.directory / "connection.lock"
        with lock_path.open("a+b") as lock:
            try:
                if os.name == "nt":
                    import msvcrt

                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise AlreadyRunning("A connection is already running for this device") from None
            yield
