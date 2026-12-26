"""Offline instance backup, verification and restore (M7-05, m16 §3–§4).

A backup destination is a folder that holds content-addressed blobs shared by every run
(``objects/``) and one folder per run (``runs/<run>/``) with the database dump, the encrypted
secrets archive and a manifest. The dump and required library objects use one exported snapshot.
Uploads still in progress are skipped.

The dump is taken with ``pg_dump`` as ``mantle_backup`` (read-only, ``BYPASSRLS``). The secrets
folder is encrypted with AES-256-GCM under a key derived from an operator passphrase with
Argon2id; the passphrase is never stored. Restore runs as the PostgreSQL superuser on a freshly
bootstrapped, empty database, in one transaction, so a failed restore leaves nothing behind.
Connection details reach the PostgreSQL tools through libpq environment variables, never argv.
"""

import base64
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from collections.abc import Iterator, Mapping
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from argon2.low_level import Type, hash_secret_raw
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from mantle.core.clock import SystemClock
from mantle.core.device_pki import load_device_ca
from mantle.core.secrets import (
    DEVICE_CA_FILE,
    SecretError,
    is_secret_filename,
    load_secrets,
    read_secret_file,
)
from mantle.substrate.backup_protocol import BackupDatabase
from mantle.substrate.backup_protocol import BackupError as BackupError

FORMAT = "mantle-backup/1"
MIN_PASSPHRASE = 12
SKIPPED_STORAGE = frozenset({"library-parts"})
"""Resumable uploads in progress are not part of a backup."""
PG_MAJOR = 16
BOOTSTRAP_EXTENSIONS = frozenset({"vector"})
"""Created by ``migrations/bootstrap.sh`` on the target before a restore."""
_RUN = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]{8}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_EXTENSION = re.compile(r"^\d+;\s+\d+\s+\d+\s+(?:EXTENSION\s+-|COMMENT\s+-\s+EXTENSION)\s+(\S+)")


@dataclass(frozen=True, slots=True)
class KdfParameters:
    time_cost: int = 3
    memory_cost: int = 64 * 1024
    """KiB."""
    parallelism: int = 1


@dataclass(frozen=True, slots=True)
class BackupResult:
    run_id: str
    folder: Path
    blobs: int
    new_blobs: int
    size: int


def _libpq_env(url: str) -> dict[str, str]:
    parts = urlsplit(url)
    if parts.scheme not in ("postgresql", "postgres", "postgresql+psycopg"):
        raise BackupError("The database URL must be a PostgreSQL URL")
    env = {
        key: value
        for key, value in os.environ.items()
        if (not key.startswith(("PG", "MANTLE_")) or key == "PGSSLROOTCERT")
    }
    if parts.hostname:
        env["PGHOST"] = parts.hostname
    if parts.port:
        env["PGPORT"] = str(parts.port)
    if parts.username:
        env["PGUSER"] = unquote(parts.username)
    if parts.password:
        env["PGPASSWORD"] = unquote(parts.password)
    database = parts.path.lstrip("/")
    if not re.fullmatch("[A-Za-z0-9_.-]+", unquote(database)):
        raise BackupError("The database URL must name a database")
    env["PGDATABASE"] = unquote(database)
    for pair in filter(None, parts.query.split("&")):
        key, _, value = pair.partition("=")
        if key == "sslmode":
            env["PGSSLMODE"] = unquote(value)
    return env


def _tool(name: str) -> str:
    """Find a PostgreSQL client tool whose major version matches the server's.

    A newer pg_restore writes settings that a PostgreSQL 16 server rejects, so
    the tool is looked up in ``MANTLE_PG_BIN``, then the Debian/Ubuntu folder
    for version 16, then ``PATH``, and must report version 16.
    """
    candidates = []
    if configured := os.environ.get("MANTLE_PG_BIN"):
        candidates.append(Path(configured) / name)
    candidates.append(Path(f"/usr/lib/postgresql/{PG_MAJOR}/bin") / name)
    if on_path := shutil.which(name):
        candidates.append(Path(on_path))
    for candidate in candidates:
        if not candidate.is_file() or not os.access(candidate, os.X_OK):
            continue
        reported = _run([str(candidate), "--version"], {"PATH": os.environ.get("PATH", "")})
        match = re.search(r"\(PostgreSQL\)\s+(\d+)", reported)
        if match and int(match.group(1)) == PG_MAJOR:
            return str(candidate)
        found = match.group(1) if match else "unknown"
        raise BackupError(
            f"{candidate} is PostgreSQL {found}; install the PostgreSQL {PG_MAJOR} client tools "
            "or set MANTLE_PG_BIN to their folder"
        )
    raise BackupError(
        f"{name} is not installed; install the PostgreSQL {PG_MAJOR} client tools "
        "or set MANTLE_PG_BIN to their folder"
    )


def _restore_hint(stderr: str) -> str:
    # The same output may include SQL, row contents and credentials. Only return fixed labels.
    message = next((s for s in stderr.splitlines() if s.startswith("pg_restore: error:")), "")
    reasons = {
        "out of shared memory": "shared memory exhausted",
        "No space left on device": "disk full",
        "permission denied": "permission denied",
        "must be owner": "owner required",
        "already exists": "duplicate object",
        "does not exist": "missing object",
        "violates unique constraint": "unique constraint",
        "violates foreign key constraint": "foreign key constraint",
        "violates check constraint": "check constraint",
        "violates not-null constraint": "not-null constraint",
        "unrecognized configuration parameter": "unknown setting",
        "syntax error": "syntax error",
        "connection to server": "connection failed",
    }
    reason = next((label for text, label in reasons.items() if text in message), "")
    command = re.search(
        r"^Command was: (CREATE (?:UNIQUE INDEX|INDEX|TABLE|FUNCTION|EXTENSION|POLICY|TRIGGER)"
        r"|ALTER TABLE|GRANT|REVOKE|SET|COPY)\b",
        stderr,
        re.MULTILINE,
    )
    operation = command[1] if command else "COPY" if "COPY failed for table" in message else ""
    return (f": {reason}" if reason else "") + (f" [{operation}]" if operation else "")


def _run(argv: list[str], env: Mapping[str, str]) -> str:
    try:
        done = subprocess.run(  # noqa: S603 - fixed tool paths and arguments.
            argv, env=dict(env), capture_output=True, text=True, check=False, timeout=6 * 3600
        )
    except subprocess.TimeoutExpired:
        raise BackupError(f"{Path(argv[0]).name} did not finish in time") from None
    except (OSError, UnicodeError):
        raise BackupError("PostgreSQL client unavailable or unreadable") from None
    if done.returncode != 0:
        tool = Path(argv[0])
        hint = _restore_hint(done.stderr) if tool.stem == "pg_restore" else ""
        raise BackupError(f"{tool.name} failed (exit {done.returncode}){hint}")
    return done.stdout


def _open_object(path: Path) -> io.BufferedReader:
    # A Windows rename can make a name visible just before releasing its handle.
    for delay in (0.01, 0.02, 0.04, 0.08, 0.16):
        try:
            return path.open("rb")
        except PermissionError:
            time.sleep(delay)
    return path.open("rb")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with _open_object(path) as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _object(destination: Path, sha: str) -> Path:
    return destination / "objects" / sha[:2] / sha


def _storage_files(storage: Path) -> Iterator[Path]:
    if not storage.is_dir() or storage.is_symlink():
        raise BackupError("Select the existing local storage directory")
    for path in sorted(storage.rglob("*")):
        relative = path.relative_to(storage)
        if relative.parts[0] in SKIPPED_STORAGE or path.is_symlink() or not path.is_file():
            continue
        yield path


def derive_key(passphrase: str, salt: bytes, kdf: KdfParameters) -> bytes:
    return bytes(
        hash_secret_raw(
            passphrase.encode("utf-8"),
            salt,
            time_cost=kdf.time_cost,
            memory_cost=kdf.memory_cost,
            parallelism=kdf.parallelism,
            hash_len=32,
            type=Type.ID,
        )
    )


def _archive_secrets(folder: Path) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for path in sorted(folder.iterdir()):
            if path.is_file() and not path.is_symlink():
                info = archive.gettarinfo(str(path), arcname=path.name)
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                info.mode = 0o600
                with path.open("rb") as handle:
                    archive.addfile(info, handle)
    return buffer.getvalue()


def _check_passphrase(passphrase: str) -> None:
    if len(passphrase) < MIN_PASSPHRASE:
        raise BackupError(f"The backup passphrase needs at least {MIN_PASSPHRASE} characters")


def _keys(path: Path) -> None:
    try:
        load_secrets(path)
        if (path / DEVICE_CA_FILE).exists():
            load_device_ca(path, SystemClock())
    except (SecretError, ValueError):
        raise BackupError("Missing or invalid instance keys") from None


def _separate(*paths: Path | None) -> None:
    seen: list[Path] = []
    for path in paths:
        if path is None:
            continue
        resolved = path.resolve()
        if (
            path.is_symlink()
            or resolved == Path(resolved.anchor)
            or any(
                resolved.is_relative_to(other) or other.is_relative_to(resolved) for other in seen
            )
        ):
            raise BackupError("Use separate, non-overlapping backup, storage and secrets folders")
        seen.append(resolved)


def create_backup(
    *,
    database: BackupDatabase,
    database_url: str,
    storage: Path,
    secrets_dir: Path | None,
    destination: Path,
    passphrase: str | None,
    schema_head: str,
    version: str,
    kdf: KdfParameters = KdfParameters(),
    now: datetime | None = None,
) -> BackupResult:
    """Write one backup run into ``destination`` and return what it holds."""
    _separate(storage, secrets_dir, destination)
    if not storage.is_dir():
        raise BackupError("Select the existing local storage directory")
    if secrets_dir is not None:
        if passphrase is None:
            raise BackupError("Set a backup passphrase, or back up without the secrets folder")
        _check_passphrase(passphrase)
        if not secrets_dir.is_dir():
            raise BackupError("The secrets folder does not exist")
        _keys(secrets_dir)
    moment = (now or SystemClock().now()).astimezone(UTC)
    run_id = f"{moment:%Y%m%dT%H%M%SZ}-{secrets.token_hex(4)}"
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    final = destination / "runs" / run_id
    run = final.with_name(".pending-" + run_id)
    run.mkdir(parents=True, mode=0o700)
    try:
        return _fill_run(
            run,
            run_id=run_id,
            moment=moment,
            database=database,
            database_url=database_url,
            storage=storage,
            secrets_dir=secrets_dir,
            destination=destination,
            passphrase=passphrase,
            schema_head=schema_head,
            version=version,
            kdf=kdf,
        )
    except BaseException:
        # A run without its manifest is useless; stored files stay for the next run.
        shutil.rmtree(run, ignore_errors=True)
        raise


def _publish_object(partial: Path, target: Path, digest: str) -> bool:
    """Atomically add one immutable object. A simultaneous publisher can win."""
    try:
        if sys.platform == "win32":
            # Windows rename refuses to overwrite an existing destination.
            partial.rename(target)
        else:
            # Serialize the existence check and rename on local POSIX filesystems.
            # A stable directory inode avoids lock-file creation/removal races.
            import fcntl

            fd = os.open(target.parent, os.O_RDONLY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                if target.exists() or target.is_symlink():
                    raise FileExistsError
                partial.rename(target)
            finally:
                os.close(fd)
    except OSError as error:
        if not target.is_file() or target.is_symlink():
            raise BackupError("Cannot publish a backup object") from error
        if _sha256(target) != digest:
            raise BackupError("Stored object is damaged") from None
        return False
    return True


def _fill_run(
    run: Path,
    *,
    run_id: str,
    moment: datetime,
    database: BackupDatabase,
    database_url: str,
    storage: Path,
    secrets_dir: Path | None,
    destination: Path,
    passphrase: str | None,
    schema_head: str,
    version: str,
    kdf: KdfParameters,
) -> BackupResult:
    env = _libpq_env(database_url)
    dump = run / "database.dump"
    with database.snapshot(env, schema_head) as snapshot:
        required = dict(snapshot.required)
        _run(
            [
                _tool("pg_dump"),
                "--format=custom",
                "--no-password",
                f"--snapshot={snapshot.name}",
                f"--file={dump}",
            ],
            env,
        )
    blobs: list[dict[str, Any]] = []
    new_blobs = 0
    for path in _storage_files(storage):
        try:
            sha = _sha256(path)
            target = _object(destination, sha)
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as pending:
                    partial = Path(pending.name)
                try:
                    shutil.copyfile(path, partial)
                    if _sha256(partial) != sha:
                        raise BackupError("A stored file changed while it was being copied")
                    if _publish_object(partial, target, sha):
                        new_blobs += 1
                finally:
                    partial.unlink(missing_ok=True)
            elif target.is_symlink() or _sha256(target) != sha:
                raise BackupError("Stored object is damaged")
        except FileNotFoundError:
            # Missing references are checked against the exported snapshot below.
            continue
        relative = path.relative_to(storage).as_posix()
        expected = required.pop(relative, None)
        if expected and expected != (sha, target.stat().st_size):
            raise BackupError("Referenced storage object is damaged")
        blobs.append(
            {
                "path": path.relative_to(storage).as_posix(),
                "sha256": sha,
                "size": target.stat().st_size,
            }
        )

    if required:
        raise BackupError("Snapshot references missing storage objects")
    toc = _run([_tool("pg_restore"), "--list", str(dump)], env)
    extensions = sorted(
        {match.group(1) for line in toc.splitlines() if (match := _EXTENSION.match(line))}
    )

    manifest: dict[str, Any] = {
        "format": FORMAT,
        "run_id": run_id,
        "created_at": moment.isoformat(),
        "mantle_version": version,
        "schema_head": schema_head,
        "database": {
            "file": dump.name,
            "sha256": _sha256(dump),
            "size": dump.stat().st_size,
            "extensions": extensions,
        },
        "secrets": None,
        "blobs": blobs,
    }
    if secrets_dir is not None and passphrase is not None:
        salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
        sealed = AESGCM(derive_key(passphrase, salt, kdf)).encrypt(
            nonce, _archive_secrets(secrets_dir), run_id.encode()
        )
        secret_file = run / "secrets.enc"
        secret_file.write_bytes(sealed)
        manifest["secrets"] = {
            "file": secret_file.name,
            "sha256": _sha256(secret_file),
            "size": len(sealed),
            "cipher": "aes-256-gcm",
            "nonce": base64.b64encode(nonce).decode(),
            "kdf": {
                "name": "argon2id",
                "salt": base64.b64encode(salt).decode(),
                "time_cost": kdf.time_cost,
                "memory_cost": kdf.memory_cost,
                "parallelism": kdf.parallelism,
            },
        }
    body = json.dumps(manifest, indent=2, sort_keys=True).encode()
    (run / "manifest.json").write_bytes(body)
    (run / "manifest.sha256").write_text(hashlib.sha256(body).hexdigest() + "\n")
    for path in run.iterdir():
        path.chmod(0o600)
    size = sum(path.stat().st_size for path in run.iterdir())
    final = run.with_name(run_id)
    run.rename(final)
    return BackupResult(run_id, final, len(blobs), new_blobs, size)


def runs(destination: Path) -> list[str]:
    folder = destination / "runs"
    if not folder.is_dir():
        return []
    return sorted(
        path.name
        for path in folder.iterdir()
        if _RUN.fullmatch(path.name)
        and path.is_dir()
        and not path.is_symlink()
        and (path / "manifest.sha256").is_file()
    )


def load_manifest(destination: Path, run_id: str | None = None) -> tuple[Path, dict[str, Any]]:
    """The run's manifest, checked against its recorded hash."""
    found = runs(destination)
    if not found:
        raise BackupError("No backup runs were found there")
    chosen = run_id or found[-1]
    if not _RUN.match(chosen) or chosen not in found:
        raise BackupError("That backup run does not exist")
    run = destination / "runs" / chosen
    try:
        body = (run / "manifest.json").read_bytes()
        recorded = (run / "manifest.sha256").read_text().strip()
    except OSError:
        raise BackupError("The backup manifest is missing") from None
    if hashlib.sha256(body).hexdigest() != recorded:
        raise BackupError("The backup manifest does not match its hash")
    try:
        manifest = json.loads(body)
    except ValueError:
        raise BackupError("Invalid backup manifest") from None
    if not isinstance(manifest, dict):
        raise BackupError("Invalid backup manifest")
    if manifest.get("format") != FORMAT or manifest.get("run_id") != chosen:
        raise BackupError("This is not a Mantle backup run")
    return run, manifest


def verify_backup(destination: Path, run_id: str | None = None) -> dict[str, Any]:
    """Check every part of a run against the manifest; returns the manifest."""
    run, manifest = load_manifest(destination, run_id)
    _verify_files(destination, run, manifest)
    return manifest


def _verify_files(destination: Path, run: Path, manifest: Mapping[str, Any]) -> None:
    parts = [manifest["database"]] + ([manifest["secrets"]] if manifest["secrets"] else [])
    for part in parts:
        path = run / Path(part["file"]).name
        if not path.is_file() or _sha256(path) != part["sha256"]:
            raise BackupError(f"{path.name} is missing or damaged")
    seen: set[str] = set()
    for blob in manifest["blobs"]:
        name = blob["path"]
        relative = Path(name)
        if (
            not name
            or relative.anchor
            or ".." in relative.parts
            or ":" in name
            or "\\" in name
            or relative.as_posix() != name
            or name in seen
            or name == "."
        ):
            raise BackupError("The manifest lists an unsafe storage path")
        seen.add(name)
        sha = blob["sha256"]
        if not _SHA.match(sha):
            raise BackupError("The manifest lists an invalid blob")
        target = _object(destination, sha)
        if not target.is_file() or target.stat().st_size != blob["size"] or _sha256(target) != sha:
            raise BackupError(f"A stored file is missing or damaged ({sha[:12]})")


def _decrypt_secrets(run: Path, manifest: Mapping[str, Any], passphrase: str) -> bytes:
    sealed_meta = manifest["secrets"]
    kdf = sealed_meta["kdf"]
    if kdf.get("name") != "argon2id" or sealed_meta.get("cipher") != "aes-256-gcm":
        raise BackupError("The secrets archive uses an unknown format")
    if not (
        1 <= kdf["time_cost"] <= 10
        and 8 <= kdf["memory_cost"] <= 262144
        and 1 <= kdf["parallelism"] <= 8
    ):
        raise BackupError("Invalid archive parameters")
    key = derive_key(
        passphrase,
        base64.b64decode(kdf["salt"]),
        KdfParameters(int(kdf["time_cost"]), int(kdf["memory_cost"]), int(kdf["parallelism"])),
    )
    try:
        return AESGCM(key).decrypt(
            base64.b64decode(sealed_meta["nonce"]),
            (run / Path(sealed_meta["file"]).name).read_bytes(),
            manifest["run_id"].encode(),
        )
    except Exception:
        raise BackupError("The passphrase is wrong or the secrets archive is damaged") from None


def _secret_files(archive: bytes) -> Iterator[tuple[str, bytes]]:
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as members:
        for member in members:
            name = member.name
            if (
                not member.isfile()
                or "/" in name
                or "\\" in name
                or ":" in name
                or name in ("", ".", "..")
                or member.size > 1024 * 1024
            ):
                raise BackupError("The secrets archive holds an unexpected entry")
            source = members.extractfile(member)
            assert source is not None
            with source:
                yield name, source.read()


def verify_instance_backup(
    destination: Path, run_id: str | None, keys: Path, passphrase: str
) -> dict[str, Any]:
    """Check the backup against the live key ring without extracting keys to disk."""
    if run_id is None:
        # Publication atomically renames .pending-<id> to <id>. Select before
        # runs() filters unreadable or incomplete entries. Never fall back.
        run_id = max(
            (p.name for p in (destination / "runs").iterdir() if _RUN.fullmatch(p.name)),
            default=None,
        )
    if not run_id:
        raise BackupError("No backup run was selected")
    run, manifest = load_manifest(destination, run_id)
    if not manifest.get("secrets") or not isinstance(manifest["blobs"], list):
        raise BackupError("A complete backup is required")
    for part, name in (("database", "database.dump"), ("secrets", "secrets.enc")):
        path = run / name
        metadata = manifest[part]
        if (
            metadata["file"] != name
            or path.is_symlink()
            or not path.is_file()
            or type(metadata["size"]) is not int
            or metadata["size"] <= 0
            or path.stat().st_size != metadata["size"]
        ):
            raise BackupError("Invalid backup component")
    _verify_files(destination, run, manifest)
    _keys(keys)
    expected = {entry.name for entry in keys.iterdir() if is_secret_filename(entry.name)}
    seen: set[str] = set()
    for name, data in _secret_files(_decrypt_secrets(run, manifest, passphrase)):
        if name in seen:
            raise BackupError("Duplicate secret entry")
        seen.add(name)
        if is_secret_filename(name):
            if name not in expected:
                raise BackupError("Instance keys differ")
            current = read_secret_file(keys / name, max_bytes=1024 * 1024 + 1)
            if not secrets.compare_digest(current.get_secret_value(), data):
                raise BackupError("Instance keys differ")
            expected.remove(name)
    if expected:
        raise BackupError("A current or historical key is missing")
    return manifest


def _restore_secrets(run: Path, manifest: Mapping[str, Any], passphrase: str, target: Path) -> int:
    archive = _decrypt_secrets(run, manifest, passphrase)
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    if any(target.iterdir()):
        raise BackupError("The secrets folder is not empty; restore into a new instance")
    count = 0
    for name, data in _secret_files(archive):
        path = target / name
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
        count += 1
    target.chmod(0o700)
    _keys(target)
    return count


def restore_backup(
    *,
    destination: Path,
    run_id: str | None,
    database: BackupDatabase,
    superuser_url: str,
    storage: Path,
    secrets_dir: Path | None,
    passphrase: str | None,
) -> dict[str, Any]:
    """Restore a verified run into an empty, bootstrapped database and folders."""
    _separate(storage, secrets_dir, destination)
    manifest = verify_backup(destination, run_id)
    run = destination / "runs" / manifest["run_id"]
    env = _libpq_env(superuser_url)
    database.require_empty(env)
    dump = run / Path(manifest["database"]["file"]).name
    with ExitStack() as stack:
        pending = stack.enter_context(_staged(storage))
        for blob in manifest["blobs"]:
            target = pending / blob["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(_object(destination, blob["sha256"]), target)
            if _sha256(target) != blob["sha256"]:
                raise BackupError("Stored object changed during restore")
        if manifest["secrets"] and secrets_dir is not None:
            if passphrase is None:
                raise BackupError("The backup passphrase is required to restore the secrets")
            keys = stack.enter_context(_staged(secrets_dir))
            _restore_secrets(run, manifest, passphrase, keys)
        # Publish only after all validation. Unwind both folders on a database error.
        with ExitStack() as publication:
            publication.enter_context(_publish(pending, storage))
            if manifest["secrets"] and secrets_dir is not None:
                publication.enter_context(_publish(keys, secrets_dir))
            _restore_database(env, dump)
    return manifest


@contextmanager
def _staged(target: Path) -> Iterator[Path]:
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise BackupError("Restore folder is not empty")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".mantle-restore-") as folder:
        yield Path(folder)


@contextmanager
def _publish(source: Path, target: Path) -> Iterator[None]:
    existed = target.exists()
    if existed:
        target.rmdir()
    published = False
    try:
        source.rename(target)
        published = True
        yield
    except BaseException:
        if published:
            target.rename(source)
        if existed:
            target.mkdir(mode=0o700)
        raise


def _restore_database(env: Mapping[str, str], dump: Path) -> None:
    listing = _run([_tool("pg_restore"), "--list", str(dump)], env)
    kept = [
        line
        for line in listing.splitlines()
        if not ((match := _EXTENSION.match(line)) and match.group(1) in BOOTSTRAP_EXTENSIONS)
    ]
    with tempfile.NamedTemporaryFile("w", suffix=".list", delete=False) as handle:
        handle.write("\n".join(kept) + "\n")
        selection = handle.name
    try:
        _run(
            [
                _tool("pg_restore"),
                "--exit-on-error",
                "--single-transaction",
                "--no-password",
                f"--use-list={selection}",
                f"--dbname={env['PGDATABASE']}",
                str(dump),
            ],
            env,
        )
    finally:
        with suppress(OSError):
            Path(selection).unlink(missing_ok=True)
