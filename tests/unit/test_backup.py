"""Backups seal the secrets, store files once and refuse damaged or unsafe input."""

import io
import json
import tarfile
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mantle.ops import backup
from mantle.ops.backup import BackupError, KdfParameters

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
    keys.mkdir()
    (keys / "data_key").write_bytes(b"k" * 32)
    (keys / "device_ca.key").write_bytes(b"ca secret")
    return storage, keys


def _create(root: Path, storage: Path, keys: Path | None, at: int = 1) -> backup.BackupResult:
    return backup.create_backup(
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
            superuser_url=URL,
            storage=new / "storage",
            secrets_dir=new / "secrets",
            passphrase="not the right one",
        )
    manifest = backup.restore_backup(
        destination=dest,
        run_id=None,
        superuser_url=URL,
        storage=new / "storage",
        secrets_dir=new / "secrets",
        passphrase=PASSPHRASE,
    )
    assert (new / "secrets" / "device_ca.key").read_bytes() == b"ca secret"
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
