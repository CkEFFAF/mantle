from pathlib import Path

import pytest

from mantle.ops.admin import run_admin


def test_init_command_and_doctor_report_status_without_key_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    directory = tmp_path / "keys"
    database_url = "postgresql://mantle_app:sample-credential@localhost/mantle"
    monkeypatch.setenv("MANTLE_SECRETS_DIR", str(directory))
    monkeypatch.setenv("MANTLE_DATABASE_URL", database_url)

    async def check_database(dsn: str) -> bool:
        assert dsn == database_url
        return True

    assert run_admin(check_database, ["init-secrets"]) == 0
    assert run_admin(check_database, ["init-secrets"]) == 0
    assert run_admin(check_database, ["doctor"]) == 0
    captured = capsys.readouterr()
    assert captured.out.splitlines() == [
        "Initialized 3 missing key files.",
        "Initialized 0 missing key files.",
        "Secrets: OK",
        "Database: OK",
    ]
    assert captured.err == ""


def test_doctor_reports_missing_keys_and_redacts_database_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MANTLE_SECRETS_DIR", str(tmp_path / "missing"))
    monkeypatch.setenv(
        "MANTLE_DATABASE_URL", "postgresql://mantle_app:sample-credential@localhost/db"
    )

    async def check_database(dsn: str) -> bool:
        raise OSError(dsn)

    assert run_admin(check_database, ["doctor"]) == 1
    captured = capsys.readouterr()
    assert "Secrets directory is missing" in captured.err
    assert "Database: the application role or current schema is unavailable" in captured.err
    assert "sample-credential" not in captured.err
