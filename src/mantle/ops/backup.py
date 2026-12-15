"""Offline instance backup, verification and restore (M7-05, m16 §3–§4).

A backup destination is a folder that holds content-addressed blobs shared by every run
(``objects/``) and one folder per run (``runs/<run>/``) with the database dump, the encrypted
secrets archive and a manifest. Blobs are listed before the database is dumped, so every blob
the dump refers to was present when the run started; uploads still in progress are skipped.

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
import tarfile
import tempfile
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from argon2.low_level import Type, hash_secret_raw
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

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


class BackupError(RuntimeError):
    """A failure whose message is safe to print for the operator."""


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
        if not key.startswith("PG") or key in ("PGSSLROOTCERT",)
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
    if not database:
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


def _run(argv: list[str], env: Mapping[str, str]) -> str:
    try:
        done = subprocess.run(  # noqa: S603 - fixed tool paths and arguments.
            argv, env=dict(env), capture_output=True, text=True, check=False, timeout=6 * 3600
        )
    except subprocess.TimeoutExpired:
        raise BackupError(f"{Path(argv[0]).name} did not finish in time") from None
    if done.returncode != 0:
        # The tools' own messages name objects and roles, never passwords.
        detail = done.stderr.strip().splitlines()[-3:]
        raise BackupError(f"{Path(argv[0]).name} failed: {' | '.join(detail)[:600]}")
    return done.stdout


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _object(destination: Path, sha: str) -> Path:
    return destination / "objects" / sha[:2] / sha


def _storage_files(storage: Path) -> Iterator[Path]:
    if not storage.is_dir():
        return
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


def create_backup(
    *,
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
    if secrets_dir is not None:
        if passphrase is None:
            raise BackupError("Set a backup passphrase, or back up without the secrets folder")
        _check_passphrase(passphrase)
        if not secrets_dir.is_dir():
            raise BackupError("The secrets folder does not exist")
    moment = now or datetime.now(UTC)
    run_id = f"{moment:%Y%m%dT%H%M%SZ}-{secrets.token_hex(4)}"
    run = destination / "runs" / run_id
    run.mkdir(parents=True, mode=0o700)
    destination.chmod(0o700)
    try:
        return _fill_run(
            run,
            run_id=run_id,
            moment=moment,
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


def _fill_run(
    run: Path,
    *,
    run_id: str,
    moment: datetime,
    database_url: str,
    storage: Path,
    secrets_dir: Path | None,
    destination: Path,
    passphrase: str | None,
    schema_head: str,
    version: str,
    kdf: KdfParameters,
) -> BackupResult:
    blobs: list[dict[str, Any]] = []
    new_blobs = 0
    for path in _storage_files(storage):
        try:
            sha = _sha256(path)
            target = _object(destination, sha)
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                partial = target.with_suffix(".partial")
                shutil.copyfile(path, partial)
                if _sha256(partial) != sha:
                    partial.unlink(missing_ok=True)
                    raise BackupError("A stored file changed while it was being copied")
                partial.replace(target)
                new_blobs += 1
        except FileNotFoundError:
            # Deleted since it was listed; the database dump, taken later, no longer needs it.
            continue
        blobs.append(
            {
                "path": path.relative_to(storage).as_posix(),
                "sha256": sha,
                "size": target.stat().st_size,
            }
        )

    env = _libpq_env(database_url)
    dump = run / "database.dump"
    _run([_tool("pg_dump"), "--format=custom", "--no-password", f"--file={dump}"], env)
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
    return BackupResult(run_id, run, len(blobs), new_blobs, size)


def runs(destination: Path) -> list[str]:
    folder = destination / "runs"
    if not folder.is_dir():
        return []
    return sorted(path.name for path in folder.iterdir() if _RUN.match(path.name))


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
    manifest = json.loads(body)
    if manifest.get("format") != FORMAT or manifest.get("run_id") != chosen:
        raise BackupError("This is not a Mantle backup run")
    return run, manifest


def verify_backup(destination: Path, run_id: str | None = None) -> dict[str, Any]:
    """Check every part of a run against the manifest; returns the manifest."""
    run, manifest = load_manifest(destination, run_id)
    parts = [manifest["database"]] + ([manifest["secrets"]] if manifest["secrets"] else [])
    for part in parts:
        path = run / Path(part["file"]).name
        if not path.is_file() or _sha256(path) != part["sha256"]:
            raise BackupError(f"{path.name} is missing or damaged")
    for blob in manifest["blobs"]:
        sha = blob["sha256"]
        if not _SHA.match(sha):
            raise BackupError("The manifest lists an invalid blob")
        target = _object(destination, sha)
        if not target.is_file() or _sha256(target) != sha:
            raise BackupError(f"A stored file is missing or damaged ({sha[:12]})")
    return manifest


def _restore_secrets(run: Path, manifest: Mapping[str, Any], passphrase: str, target: Path) -> int:
    sealed_meta = manifest["secrets"]
    kdf = sealed_meta["kdf"]
    if kdf.get("name") != "argon2id" or sealed_meta.get("cipher") != "aes-256-gcm":
        raise BackupError("The secrets archive uses an unknown format")
    key = derive_key(
        passphrase,
        base64.b64decode(kdf["salt"]),
        KdfParameters(int(kdf["time_cost"]), int(kdf["memory_cost"]), int(kdf["parallelism"])),
    )
    try:
        archive = AESGCM(key).decrypt(
            base64.b64decode(sealed_meta["nonce"]),
            (run / Path(sealed_meta["file"]).name).read_bytes(),
            manifest["run_id"].encode(),
        )
    except Exception:
        raise BackupError("The passphrase is wrong or the secrets archive is damaged") from None
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    if any(target.iterdir()):
        raise BackupError("The secrets folder is not empty; restore into a new instance")
    count = 0
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as members:
        for member in members.getmembers():
            name = member.name
            if not member.isfile() or "/" in name or name in ("", ".", ".."):
                raise BackupError("The secrets archive holds an unexpected entry")
            source = members.extractfile(member)
            assert source is not None
            path = target / name
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(source.read())
            count += 1
    target.chmod(0o700)
    return count


def restore_backup(
    *,
    destination: Path,
    run_id: str | None,
    superuser_url: str,
    storage: Path,
    secrets_dir: Path | None,
    passphrase: str | None,
) -> dict[str, Any]:
    """Restore a verified run into an empty, bootstrapped database and folders."""
    manifest = verify_backup(destination, run_id)
    run = destination / "runs" / manifest["run_id"]
    if manifest["secrets"] and secrets_dir is not None:
        if passphrase is None:
            raise BackupError("The backup passphrase is required to restore the secrets")
        _restore_secrets(run, manifest, passphrase, secrets_dir)

    env = _libpq_env(superuser_url)
    dump = run / Path(manifest["database"]["file"]).name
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
        Path(selection).unlink(missing_ok=True)

    storage.mkdir(parents=True, exist_ok=True)
    for blob in manifest["blobs"]:
        relative = Path(blob["path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise BackupError("The manifest lists an unsafe storage path")
        target = storage / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            if _sha256(target) == blob["sha256"]:
                continue
            raise BackupError("The storage folder already holds different files")
        shutil.copyfile(_object(destination, blob["sha256"]), target)
    return manifest
