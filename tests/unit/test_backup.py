"""Backups seal the secrets, store files once and refuse damaged or unsafe input."""

import io
import json
import os
import subprocess
import tarfile
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mantle.core.secrets import init_secrets
from mantle.ops import backup
from mantle.ops.backup import BackupError, KdfParameters
from mantle.substrate.backup_fakes import InMemoryBackupDatabase

FAST = KdfParameters(time_cost=1, memory_cost=8, parallelism=1)
PASSPHRASE = "correct horse battery staple"
URL = "postgresql://mantle_backup:s%40cret@db.internal:5433/mantle?sslmode=require"
TOC = """;
; Archive created at 2026-12-13
3; 3079 16385 EXTENSION - vector
4247; 0 0 COMMENT - EXTENSION vector
4; 3079 16390 EXTENSION - pg_trgm
5; 0 0 COMMENT - SCHEMA public pg_database_owner
6; 1259 16400 TABLE public scopes mantle_owner
"""


@pytest.fixture
def tools(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], dict[str, str]]]:
    calls: list[tuple[list[str], dict[str, str]]] = []

    def run(argv: list[str], env: Mapping[str, str]) -> str:
        calls.append((argv, dict(env)))
        if Path(argv[0]).name == "pg_dump":
            target = next(a for a in argv if a.startswith("--file=")).removeprefix("--file=")
            Path(target).write_bytes(b"PGDMP fake dump")
            return ""
        if "--list" in argv:
            return TOC
        return ""

    monkeypatch.setattr(backup, "_run", run)
    monkeypatch.setattr(backup, "_tool", lambda name: f"/usr/bin/{name}")
    return calls


def _instance(root: Path) -> tuple[Path, Path]:
    storage, keys = root / "storage", root / "secrets"
    (storage / "objects" / "ab").mkdir(parents=True)
    (storage / "objects" / "ab" / "one").write_bytes(b"first file")
    (storage / "objects" / "two").write_bytes(b"second file")
    (storage / "library-parts" / "u").mkdir(parents=True)
    (storage / "library-parts" / "u" / "part").write_bytes(b"in progress")
    init_secrets(keys)
    (keys / "data_key").write_bytes(b"k" * 32)
    (keys / "device_ca.key").write_bytes(b"ca secret")
    return storage, keys


def _create(root: Path, storage: Path, keys: Path | None, at: int = 1) -> backup.BackupResult:
    return backup.create_backup(
        database=InMemoryBackupDatabase("0045"),
        database_url=URL,
        storage=storage,
        secrets_dir=keys,
        destination=root / "dest",
        passphrase=PASSPHRASE,
        schema_head="0045",
        version="0.1.0",
        kdf=FAST,
        now=datetime(2026, 12, 13, 3, 0, at, tzinfo=UTC),
    )


def test_a_backup_seals_secrets_and_stores_each_file_once(
    tmp_path: Path, tools: list[tuple[list[str], dict[str, str]]]
) -> None:
    storage, keys = _instance(tmp_path)
    first = _create(tmp_path, storage, keys)
    assert (first.blobs, first.new_blobs) == (2, 2)
    second = _create(tmp_path, storage, keys, at=2)
    assert (second.blobs, second.new_blobs) == (2, 0)
    assert backup.runs(tmp_path / "dest") == [first.run_id, second.run_id]

    manifest = backup.verify_backup(tmp_path / "dest", first.run_id)
    assert manifest["schema_head"] == "0045"
    assert manifest["database"]["extensions"] == ["pg_trgm", "vector"]
    assert sorted(blob["path"] for blob in manifest["blobs"]) == ["objects/ab/one", "objects/two"]
    sealed = (first.folder / "secrets.enc").read_bytes()
    assert b"ca secret" not in sealed and b"k" * 32 not in sealed

    dump, env = tools[0]
    assert URL not in " ".join(dump) and "s@cret" not in " ".join(dump)
    assert (env["PGHOST"], env["PGPORT"], env["PGUSER"]) == ("db.internal", "5433", "mantle_backup")
    assert (env["PGPASSWORD"], env["PGDATABASE"], env["PGSSLMODE"]) == (
        "s@cret",
        "mantle",
        "require",
    )


def test_damage_and_tampering_are_detected(
    tmp_path: Path, tools: list[tuple[list[str], dict[str, str]]]
) -> None:
    storage, keys = _instance(tmp_path)
    run = _create(tmp_path, storage, keys)
    dest = tmp_path / "dest"
    stored = [p for p in (dest / "objects").rglob("*") if p.is_file()]
    assert len(stored) == 2
    stored[0].write_bytes(b"changed")
    with pytest.raises(BackupError, match="missing or damaged"):
        backup.verify_backup(dest)
    stored[0].unlink()
    manifest = run.folder / "manifest.json"
    body = json.loads(manifest.read_bytes())
    body["schema_head"] = "9999"
    manifest.write_text(json.dumps(body))
    with pytest.raises(BackupError, match="does not match its hash"):
        backup.verify_backup(dest)
    with pytest.raises(BackupError, match="does not exist"):
        backup.verify_backup(dest, "../../etc")


def test_restore_needs_the_passphrase_and_an_empty_instance(
    tmp_path: Path, tools: list[tuple[list[str], dict[str, str]]]
) -> None:
    storage, keys = _instance(tmp_path)
    _create(tmp_path, storage, keys)
    dest, new = tmp_path / "dest", tmp_path / "new"
    with pytest.raises(BackupError, match="passphrase is wrong"):
        backup.restore_backup(
            destination=dest,
            run_id=None,
            database=InMemoryBackupDatabase("0045"),
            superuser_url=URL,
            storage=new / "storage",
            secrets_dir=new / "secrets",
            passphrase="not the right one",
        )
    manifest = backup.restore_backup(
        destination=dest,
        run_id=None,
        database=InMemoryBackupDatabase("0045"),
        superuser_url=URL,
        storage=new / "storage",
        secrets_dir=new / "secrets",
        passphrase=PASSPHRASE,
    )
    assert (new / "secrets" / "device_ca.key").read_bytes() == b"ca secret"
    assert (new / "secrets" / "data_key").read_bytes() == b"k" * 32
    if os.name == "posix":
        assert (new / "secrets" / "data_key").stat().st_mode & 0o777 == 0o600
    assert (new / "storage" / "objects" / "ab" / "one").read_bytes() == b"first file"
    assert not (new / "storage" / "library-parts").exists()
    restore = [argv for argv, _ in tools if "--single-transaction" in argv]
    assert len(restore) == 1 and "--exit-on-error" in restore[0]
    assert manifest["blobs"]

    # The bootstrap extension is skipped; others are restored with the dump.
    selection = [a for a in restore[0] if a.startswith("--use-list=")]
    assert selection
    with pytest.raises(BackupError, match="not empty"):
        backup.restore_backup(
            destination=dest,
            run_id=None,
            database=InMemoryBackupDatabase("0045"),
            superuser_url=URL,
            storage=new / "storage",
            secrets_dir=new / "secrets",
            passphrase=PASSPHRASE,
        )


def test_backups_refuse_weak_passphrases_and_unsafe_archives(
    tmp_path: Path, tools: list[tuple[list[str], dict[str, str]]]
) -> None:
    storage, keys = _instance(tmp_path)
    with pytest.raises(BackupError, match="at least 12"):
        backup.create_backup(
            database=InMemoryBackupDatabase("0045"),
            database_url=URL,
            storage=storage,
            secrets_dir=keys,
            destination=tmp_path / "dest",
            passphrase="short",
            schema_head="0045",
            version="0.1.0",
            kdf=FAST,
        )
    with pytest.raises(BackupError, match="PostgreSQL URL"):
        backup._libpq_env("mysql://x@y/z")  # noqa: SLF001

    run = _create(tmp_path, storage, keys)
    manifest = json.loads((run.folder / "manifest.json").read_bytes())
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        info = tarfile.TarInfo("../escape")
        info.size = 1
        archive.addfile(info, io.BytesIO(b"x"))
    sealed = manifest["secrets"]
    key = backup.derive_key(PASSPHRASE, backup.base64.b64decode(sealed["kdf"]["salt"]), FAST)
    nonce = backup.base64.b64decode(sealed["nonce"])
    evil = backup.AESGCM(key).encrypt(nonce, buffer.getvalue(), run.run_id.encode())
    (run.folder / "secrets.enc").write_bytes(evil)
    with pytest.raises(BackupError, match="unexpected entry"):
        backup._restore_secrets(run.folder, manifest, PASSPHRASE, tmp_path / "s")  # noqa: SLF001


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            'pg_restore: error: could not execute query: ERROR:  relation "private" does not exist\n'
            "Command was: CREATE INDEX private ON public.private (private);",
            "pg_restore failed (exit 1): missing object [CREATE INDEX]",
        ),
        (
            'pg_restore: error: COPY failed for table "private": ERROR:  '
            'duplicate key value violates unique constraint "private"\nDETAIL: private',
            "pg_restore failed (exit 1): unique constraint [COPY]",
        ),
        (
            "pg_restore: error: could not execute query: ERROR:  out of shared memory\nHINT: private",
            "pg_restore failed (exit 1): shared memory exhausted",
        ),
        ("pg_restore: error: private\nCommand was: private", "pg_restore failed (exit 1)"),
    ],
)
def test_restore_diagnostics_never_echo_database_output(
    monkeypatch: pytest.MonkeyPatch, error: str, expected: str
) -> None:
    def failed(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 1, stdout="private", stderr=error)

    monkeypatch.setattr(subprocess, "run", failed)
    with pytest.raises(BackupError) as caught:
        backup._run(["pg_restore", "--dbname=private"], {"PGPASSWORD": "private"})
    assert str(caught.value) == expected


def test_selection_keeps_everything_but_the_bootstrap_extension(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    written: list[str] = []

    def run(argv: list[str], env: Mapping[str, str]) -> str:
        if Path(argv[0]).name == "pg_dump":
            Path(argv[-1].removeprefix("--file=")).write_bytes(b"dump")
            return ""
        if "--list" in argv:
            return TOC
        written.append(Path(next(a for a in argv if a.startswith("--use-list="))[11:]).read_text())
        return ""

    monkeypatch.setattr(backup, "_run", run)
    monkeypatch.setattr(backup, "_tool", lambda name: f"/usr/bin/{name}")
    storage, _ = _instance(tmp_path)
    backup.create_backup(
        database=InMemoryBackupDatabase("0045"),
        database_url=URL,
        storage=storage,
        secrets_dir=None,
        destination=tmp_path / "dest",
        passphrase=None,
        schema_head="0045",
        version="0.1.0",
    )
    backup.restore_backup(
        destination=tmp_path / "dest",
        run_id=None,
        database=InMemoryBackupDatabase("0045"),
        superuser_url=URL,
        storage=tmp_path / "restored",
        secrets_dir=tmp_path / "unused",
        passphrase=None,
    )
    (selection,) = written
    assert "EXTENSION - vector" not in selection and "COMMENT - EXTENSION vector" not in selection
    assert "EXTENSION - pg_trgm" in selection and "TABLE public scopes" in selection
    assert not (tmp_path / "unused").exists()


def _fake_client(folder: Path, name: str, version: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    tool = folder / name
    tool.write_text(f"#!/bin/sh\necho '{name} (PostgreSQL) {version}'\n")
    tool.chmod(0o755)


def test_client_tools_must_match_the_server_major_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name == "nt":
        # Windows cannot execute a POSIX shebang fixture.
        def version(argv: list[str], env: Mapping[str, str]) -> str:
            assert argv[1:] == ["--version"]
            return Path(argv[0]).read_text().splitlines()[1].removeprefix("echo '").rstrip("'")

        monkeypatch.setattr(backup, "_run", version)
    _fake_client(tmp_path / "pg16", "pg_restore", "16.6")
    monkeypatch.setenv("MANTLE_PG_BIN", str(tmp_path / "pg16"))
    assert backup._tool("pg_restore") == str(tmp_path / "pg16" / "pg_restore")

    _fake_client(tmp_path / "pg18", "pg_restore", "18.1")
    monkeypatch.setenv("MANTLE_PG_BIN", str(tmp_path / "pg18"))
    with pytest.raises(BackupError, match="is PostgreSQL 18"):
        backup._tool("pg_restore")


def test_files_deleted_mid_backup_are_skipped_and_failed_runs_leave_nothing(
    tmp_path: Path, tools: list[tuple[list[str], dict[str, str]]], monkeypatch: pytest.MonkeyPatch
) -> None:
    storage, keys = _instance(tmp_path)
    listed = list(backup._storage_files(storage))
    gone = storage / "objects" / "deleted"
    monkeypatch.setattr(backup, "_storage_files", lambda _: iter([gone, *listed]))
    made = _create(tmp_path, storage, keys)
    _, manifest = backup.load_manifest(tmp_path / "dest", made.run_id)
    assert [blob["path"] for blob in manifest["blobs"]] == [
        "objects/ab/one",
        "objects/two",
    ]

    def broken(argv: list[str], env: Mapping[str, str]) -> str:
        raise backup.BackupError("pg_dump failed (exit 1)")

    monkeypatch.setattr(backup, "_run", broken)
    with pytest.raises(backup.BackupError):
        _create(tmp_path, storage, keys, at=2)
    assert backup.runs(tmp_path / "dest") == [made.run_id]


def test_restore_rejects_occupied_target_and_rolls_back_file_publication(
    tmp_path: Path, tools: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, keys = _instance(tmp_path)
    _create(tmp_path, source, keys)
    storage = tmp_path / "new"
    storage.mkdir()
    secrets = tmp_path / "fresh"
    database = InMemoryBackupDatabase("0045", empty=False)

    def restore() -> None:
        backup.restore_backup(
            destination=tmp_path / "dest",
            run_id=None,
            superuser_url=URL,
            database=database,
            storage=storage,
            secrets_dir=secrets,
            passphrase=PASSPHRASE,
        )

    with pytest.raises(BackupError, match="database is not empty"):
        restore()
    database.empty = True

    def fail(*args: object) -> None:
        assert (storage / "objects" / "two").is_file()
        assert (secrets / "password_pepper").is_file()
        raise BackupError("restore interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(backup, "_restore_database", fail)
        with pytest.raises(BackupError, match="interrupted"):
            restore()
    assert list(storage.iterdir()) == [] and not secrets.exists()
    assert not list(tmp_path.glob(".mantle-restore-*"))
    restore()
    assert (storage / "objects" / "two").is_file()


def test_missing_storage_keys_or_snapshot_objects_do_not_publish_runs(
    tmp_path: Path, tools: object
) -> None:
    storage, keys = _instance(tmp_path)
    with pytest.raises(BackupError, match="storage directory"):
        _create(tmp_path, tmp_path / "wrong", keys)
    (keys / "password_pepper").unlink()
    with pytest.raises(BackupError, match="invalid instance keys"):
        _create(tmp_path, storage, keys)
    with pytest.raises(BackupError, match="separate"):
        backup.create_backup(
            database=InMemoryBackupDatabase("0045"),
            database_url=URL,
            storage=storage,
            secrets_dir=None,
            destination=storage / "dest",
            passphrase=None,
            schema_head="0045",
            version="test",
        )
    for database, problem in [
        (InMemoryBackupDatabase("0001"), "schema version"),
        (InMemoryBackupDatabase("0045", {"objects/absent": ("0" * 64, 0)}), "missing storage"),
        (InMemoryBackupDatabase("0045", {"objects/two": ("0" * 64, 0)}), "damaged"),
    ]:
        with pytest.raises(BackupError, match=problem):
            backup.create_backup(
                database=database,
                database_url=URL,
                storage=storage,
                secrets_dir=None,
                destination=tmp_path / "dest",
                passphrase=None,
                schema_head="0045",
                version="test",
            )
    assert not backup.runs(tmp_path / "dest")


def test_concurrent_runs_share_complete_objects_only(
    tmp_path: Path, tools: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    ready = Barrier(2, timeout=15)
    publish = backup._publish_object  # noqa: SLF001

    def race(partial: Path, target: Path, digest: str) -> bool:
        ready.wait()
        return publish(partial, target, digest)

    monkeypatch.setattr(backup, "_publish_object", race)

    storage, keys = _instance(tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(_create, tmp_path, storage, keys) for _ in range(2)]
        results = [job.result() for job in jobs]
        ids = {item.run_id for item in results}
        assert sum(item.new_blobs for item in results) == 2
    dest = tmp_path / "dest"
    assert len(ids) == 2 and set(backup.runs(dest)) == ids
    for uid in ids:
        assert len(backup.verify_backup(dest, uid)["blobs"]) == 2
    assert len([p for p in (dest / "objects").rglob("*") if p.is_file()]) == 2


def test_pg_tool_failure_does_not_print_the_server_diagnostic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess([], 2, "", "private diagnostic"),
    )
    with pytest.raises(BackupError, match="exit 2") as error:
        backup._run(["pg_dump"], {})  # noqa: SLF001
    assert "private" not in str(error.value)


def test_concurrent_publisher_never_replaces_a_damaged_object(tmp_path: Path) -> None:
    target = tmp_path / "original"
    target.write_bytes(b"invalid")
    partial = tmp_path / "partial"
    partial.write_bytes(b"expected")
    with pytest.raises(BackupError, match="damaged"):
        backup._publish_object(partial, target, backup._sha256(partial))  # noqa: SLF001
    assert target.read_bytes() == b"invalid"


@pytest.mark.parametrize("permanent", [False, True])
def test_concurrent_digest_open_has_bounded_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, permanent: bool
) -> None:
    import hashlib

    path = tmp_path / "open"
    path.write_bytes(b"object")
    waits: list[float] = []
    original = Path.open

    def delayed(self: Path, *args, **kwargs):
        if self == path and (permanent or len(waits) < 2):
            raise PermissionError
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", delayed)
    monkeypatch.setattr(backup.time, "sleep", waits.append)
    if permanent:
        with pytest.raises(PermissionError):
            backup._sha256(path)  # noqa: SLF001
        assert len(waits) == 5
    else:
        assert backup._sha256(path) == hashlib.sha256(b"object").hexdigest()  # noqa: SLF001
        assert len(waits) == 2
