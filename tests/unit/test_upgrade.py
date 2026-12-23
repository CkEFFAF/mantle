"""An upgrade preview must not mutate the source database, backup or keys."""

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from mantle.core.fakes import FakeClock
from mantle.core.roles import SCHEMA_HEAD
from mantle.core.secrets import init_secrets
from mantle.ops import admin, backup, upgrade
from mantle.ops.upgrade import PreflightError, check_upgrade
from mantle.substrate.backup_fakes import InMemoryBackupDatabase

CREATED = datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
PASSWORD = "test preflight archive phrase"
PREVIOUS = "0110"


@pytest.fixture
def candidate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    def run(argv: list[str], env: Mapping[str, str]) -> str:
        if Path(argv[0]).name == "pg_dump":
            file = next(arg[7:] for arg in argv if arg.startswith("--file="))
            Path(file).write_bytes(b"PGDMP synthetic fixture")
        return ""

    monkeypatch.setattr(backup, "_tool", lambda name: name)
    monkeypatch.setattr(backup, "_run", run)
    storage = tmp_path / "storage"
    storage.mkdir()
    (storage / "file").write_bytes(b"synthetic content")
    keys = tmp_path / "keys"
    init_secrets(keys)
    history = keys / "data_key.v1"
    history.write_bytes(b"s" * 32)
    history.chmod(0o600)
    root = tmp_path / "backups"
    result = _backup(root, keys, CREATED)
    return dict(
        revision=PREVIOUS,
        installed=version("mantle"),
        requested=None,
        destination=root,
        run_id=result.run_id,
        keys=keys,
        require_device_ca=False,
        passphrase=PASSWORD,
        work_dir=tmp_path,
        minimum_free_bytes=None,
        clock=FakeClock(CREATED),
    )


def _backup(root: Path, keys: Path, created: datetime) -> backup.BackupResult:
    return backup.create_backup(
        database=InMemoryBackupDatabase(PREVIOUS),
        database_url="postgresql://mantle_backup@localhost/fixture",
        storage=root.parent / "storage",
        secrets_dir=keys,
        destination=root,
        passphrase=PASSWORD,
        schema_head=PREVIOUS,
        version=version("mantle"),
        kdf=backup.KdfParameters(time_cost=1, memory_cost=8, parallelism=1),
        now=created,
    )


def _files(base: Path) -> dict[Path, bytes]:
    return {p.relative_to(base): p.read_bytes() for p in base.rglob("*") if p.is_file()}


def test_default_never_skips_a_damaged_latest_run(candidate: dict[str, Any]) -> None:
    earlier = candidate["run_id"]
    candidate["run_id"] = None
    candidate["clock"].advance(timedelta(seconds=1))
    root = candidate["destination"]
    newer = _backup(root, candidate["keys"], candidate["clock"].now())
    (root / "runs" / ".pending-20261215T120002Z-12345678").mkdir()
    assert check_upgrade(**candidate).backup_run == newer.run_id
    (newer.folder / "manifest.sha256").unlink()
    with pytest.raises(PreflightError, match="verify"):
        check_upgrade(**candidate)
    candidate["run_id"] = earlier
    assert check_upgrade(**candidate).backup_run == earlier


def test_upgrade_preview_only_supports_a_tested_step(
    candidate: dict[str, Any], tmp_path: Path
) -> None:
    before = _files(tmp_path)
    candidate["clock"].advance(timedelta(days=1, microseconds=-1))
    plan = check_upgrade(**candidate)
    assert plan.dry_run and plan.backup_age_seconds == 86399
    assert plan.source_revision == PREVIOUS and plan.target_revision == SCHEMA_HEAD
    assert plan.free_bytes > 0 and plan.minimum_free_bytes is None
    assert _files(tmp_path) == before
    migrations = ScriptDirectory.from_config(Config("alembic.ini"))
    for source, target in upgrade.TESTED_TRANSITIONS:
        assert migrations.get_revision(target).down_revision == source


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("revision", None, "single database"),
        ("revision", "0050", "intermediate"),
        ("revision", "0055", "intermediate"),
        ("revision", "0057", "intermediate"),
        ("revision", SCHEMA_HEAD, "does not match"),
        ("passphrase", "", "PASSPHRASE"),
        ("passphrase", "invalid key", "verify"),
        ("require_device_ca", True, "CA is missing"),
        ("run_id", "invalid", "verify"),
        ("run_id", "", "verify"),
        ("installed", "not-a-release", "Invalid target"),
        ("installed", "0.0.1", "newer release"),
        ("requested", "2.0.0", "requested"),
        ("minimum_free_bytes", 0, "positive"),
        ("minimum_free_bytes", 2**100, "Insufficient"),
    ],
)
def test_ineligible_plan(
    candidate: dict[str, Any], field: str, value: object, message: str
) -> None:
    candidate[field] = value
    with pytest.raises(PreflightError, match=message):
        check_upgrade(**candidate)


@pytest.mark.parametrize("age", [-1, 86400, 86401])
def test_recent_backups_only(candidate: dict[str, Any], age: int) -> None:
    candidate["clock"].advance(timedelta(seconds=age))
    with pytest.raises(PreflightError, match="24 hours"):
        check_upgrade(**candidate)


def _edit_manifest(candidate: dict[str, Any], **changes: Any) -> None:
    folder = candidate["destination"] / "runs" / candidate["run_id"]
    path = folder / "manifest.json"
    manifest = json.loads(path.read_bytes())
    path.write_bytes(json.dumps({**manifest, **changes}).encode())
    (folder / "manifest.sha256").write_text(hashlib.sha256(path.read_bytes()).hexdigest())


def test_current_revision_and_working_space(candidate: dict[str, Any]) -> None:
    candidate["revision"] = SCHEMA_HEAD
    _edit_manifest(candidate, schema_head=SCHEMA_HEAD)
    plan = check_upgrade(**candidate)
    assert plan.source_revision == plan.target_revision == SCHEMA_HEAD
    candidate["work_dir"] /= "missing"
    with pytest.raises(PreflightError, match="directory"):
        check_upgrade(**candidate)
    assert not candidate["work_dir"].exists()


@pytest.mark.parametrize("when", ["2026-12-15T12:00:00", "2026-12-15T12:00:01+00:00", "bad"])
def test_invalid_backup_timestamp(candidate: dict[str, Any], when: str) -> None:
    _edit_manifest(candidate, created_at=when)
    with pytest.raises(PreflightError):
        check_upgrade(**candidate)


@pytest.mark.parametrize(
    "problem", ["different", "rotated", "missing_history", "no_keys", "blob", "dump", "sealed"]
)
def test_unusable_backups(candidate: dict[str, Any], problem: str) -> None:
    dest, keys = candidate["destination"], candidate["keys"]
    run = dest / "runs" / candidate["run_id"]
    if problem == "different":
        init_secrets(keys.parent / "other")
        candidate["keys"] = keys.parent / "other"
    elif problem == "rotated":
        new = keys / "data_key.v2"
        new.write_bytes(b"v" * 32)
        new.chmod(0o600)
    elif problem == "missing_history":
        (keys / "data_key.v1").unlink()
    elif problem == "no_keys":
        _edit_manifest(candidate, secrets=None)
    elif problem == "blob":
        next((dest / "objects").glob("*/*")).write_bytes(b"damaged")
    elif problem == "dump":
        (run / "database.dump").write_bytes(b"broken")
    else:
        (run / "secrets.enc").write_bytes(b"broken")
    with pytest.raises(PreflightError, match="verify"):
        check_upgrade(**candidate)


def test_cli_never_applies_or_discloses_credentials(
    candidate: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def unused(dsn: str) -> bool:
        raise AssertionError

    async def revision(dsn: str) -> str:
        assert "local-test-dsn" in dsn
        return PREVIOUS

    async def offline(dsn: str) -> str:
        raise OSError(dsn)

    monkeypatch.setattr(admin, "SystemClock", lambda: FakeClock(CREATED))
    monkeypatch.setenv(
        "MANTLE_DATABASE_URL", "postgresql://mantle_app:local-test-dsn@localhost/fixture"
    )
    monkeypatch.setenv("MANTLE_BACKUP_PASSPHRASE", PASSWORD)
    monkeypatch.setenv("MANTLE_SECRETS_DIR", str(candidate["keys"]))
    argv = [
        "upgrade",
        "--from",
        str(candidate["destination"]),
        "--work-dir",
        str(candidate["work_dir"]),
    ]
    with pytest.raises(SystemExit) as refusal:
        admin.run_admin(unused, argv, read_revision=revision)
    assert refusal.value.code == 2
    capsys.readouterr()
    argv += ["--dry-run", "--to", candidate["installed"], "--min-free-bytes", "1"]
    assert admin.run_admin(unused, argv, read_revision=revision) == 0
    result = capsys.readouterr()
    plan = json.loads(result.out)
    assert result.err == "" and plan["dry_run"] and plan["backup_run"] == candidate["run_id"]
    assert plan["minimum_free_bytes"] == 1 and plan["source_revision"] == PREVIOUS
    assert admin.run_admin(unused, argv, read_revision=offline) == 1
    monkeypatch.setenv("MANTLE_BACKUP_PASSPHRASE", "incorrect-archive-value")
    assert admin.run_admin(unused, argv, read_revision=revision) == 1
    monkeypatch.delenv("MANTLE_DATABASE_URL")
    assert admin.run_admin(unused, argv, read_revision=revision) == 2
    failed = capsys.readouterr()
    assert failed.out == "" and "Cannot verify" in failed.err
    for secret in ("local-test-dsn", "incorrect-archive-value", PASSWORD, str(candidate["keys"])):
        assert secret not in result.out + failed.err
