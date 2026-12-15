"""Offline plugin checks consume declarations without granting access."""

import json
import os
import sys
from pathlib import Path

import pytest

from mantle.plugins.cli import main
from mantle.plugins.manifest import (
    MAX_MANIFEST_BYTES,
    ManifestError,
    RequestedPermissions,
    compare,
    parse_manifest,
    read_manifest,
)

EXAMPLE = Path(__file__).resolve().parents[2] / "examples/plugins/manifest/mantle-plugin.toml"
BASE = EXAMPLE.read_bytes()


def test_offline_check_never_imports_the_entry_and_prints_the_requested_rights(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(tmp_path))
    (tmp_path / "study.py").write_text('raise RuntimeError("must not execute")')
    (tmp_path / "mantle-plugin.toml").write_bytes(BASE)
    assert main(["check", "--server-version", "1.0.0"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert not output["installed"] and output["compatible"] and "study" not in sys.modules
    assert output["requested"] == {
        "records": ["experiment", "run_metric"],
        "tools": ["compute.job"],
        "network": [],
        "events": ["run.ended"],
    }
    assert output["changes"]["added"] == output["requested"]
    assert main(["check", "--server-version", "2.0.0"]) == 1
    assert json.loads(capsys.readouterr().out)["compatible"] is False


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        ("org.mantle.examples.study", "plain"),
        ("org.mantle.examples.study", "org..study"),
        ("1.0.0", "01.0.0"),
        ("1.0.0", "1.0.0-01"),
        (">=1.0,<2", ""),
        (">=1.0,<2", "===unbounded"),
        (">=1.0,<2", ">=1,,<3"),
        ("python", "wasm"),
        ("study:plugin", "study()"),
        ("study:plugin", "../study:plugin"),
        ("study:plugin", "for:plugin"),
        ("compute.job", "compute.*"),
        ('"compute.job"', '"compute.job","compute.job"'),
        ("network = []", 'network = ["*.example.org"]'),
        ("network = []", 'network = ["localhost"]'),
        ("network = []", 'network = ["127.0.0.1"]'),
        ("network = []", 'network = ["host.example:443"]'),
        ('action_class = "read"', 'action_class = "none"'),
        ("version = 1", "version = true"),
        ("version = 1", "version = 0"),
        ("version = 1", 'version = "1"'),
        ("run.ended", "run.ended\\n"),
        ("[permissions]", "[permissions]\nunknown = true"),
        ("[[contributes.panels]]", "[[contributes.typo]]"),
        (
            'name = "study.summary"',
            'name = "study.summary"\n[[contributes.panels]]\nname = "study.summary"',
        ),
    ],
)
def test_rejects_invalid_or_ambiguous_declarations(original: str, replacement: str) -> None:
    assert original.encode() in BASE
    with pytest.raises(ManifestError):
        parse_manifest(BASE.replace(original.encode(), replacement.encode()))


def test_http_requires_an_exact_declared_https_host() -> None:
    http = BASE.replace(b'"python"', b'"http"').replace(
        b"study:plugin", b"https://api.example.test/rpc"
    )
    with pytest.raises(ManifestError):
        parse_manifest(http)
    valid = http.replace(b"network = []", b'network = ["api.example.test"]')
    assert parse_manifest(valid).runtime.kind == "http"
    for entry in (
        b"http://api.example.test",
        b"HTTPS://api.example.test",
        b"https://user@api.example.test",
        b"https://other.example.test",
        b"https://api.example.test/?token=hidden",
        b"https://api.example.test:8443/",
    ):
        with pytest.raises(ManifestError):
            parse_manifest(valid.replace(b"https://api.example.test/rpc", entry))


def test_upgrade_report_flags_schema_changes_and_permission_differences(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    new = tmp_path / "next.toml"
    new.write_bytes(
        BASE.replace(b"1.0.0", b"1.1.0-rc.2+build.9")
        .replace(b"version = 1", b"version = 2")
        .replace(b'"compute.job"', b'"files.read"')
        .replace(b'"read"', b'"record.write"')
        .replace(b'"study:plugin"', b'"study:main"')
    )
    assert main(["check", str(new), "--server-version", "1.1", "--previous", str(EXAMPLE)]) == 0
    changes = json.loads(capsys.readouterr().out)["changes"]
    assert changes["added"]["tools"] == ["files.read"]
    assert changes["removed"]["tools"] == ["compute.job"]
    assert changes["changed_schemas"] == ["run_metric"]
    assert changes["changed_tools"] == ["study.compare"] and changes["runtime_changed"]
    with pytest.raises(ManifestError, match="different"):
        compare(parse_manifest(BASE.replace(b"org.mantle", b"org.other")), read_manifest(EXAMPLE))


def test_bad_files_are_bounded_and_do_not_echo_configuration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "input.toml"
    for data in (
        BASE + b'\nnotallowed="private-value"',
        b"\xff",
        b'bad="private-value',
        b"x" * (MAX_MANIFEST_BYTES + 1),
    ):
        path.write_bytes(data)
        assert main(["check", str(path), "--server-version", "1.0"]) == 2
        result = capsys.readouterr()
        assert result.err and "private-value" not in result.err and not result.out
    assert main(["check", str(tmp_path)]) == 2
    assert main(["check", str(EXAMPLE), "--server-version", "foo"]) == 2
    with pytest.raises(ManifestError):
        read_manifest(tmp_path / "missing")


def test_changes_include_new_or_removed_record_types_even_if_declared_as_permissions() -> None:
    current = parse_manifest(BASE)
    previous = parse_manifest(
        BASE.replace(b'["experiment"]', b'["experiment", "run_metric"]').replace(
            b'[[contributes.record_schemas]]\nname = "run_metric"\nversion = 1', b""
        )
    )
    for left, right in [(current, previous), (previous, current)]:
        result = compare(left, right)
        assert result.changed_schemas == ["run_metric"]
        assert result.added["records"] == result.removed["records"] == []
        assert not result.runtime_changed and not result.changed_tools


def test_permission_arrays_are_bounded_and_unique() -> None:
    names = [f"record_{i}" for i in range(129)]
    data = BASE.replace(b'["experiment"]', json.dumps(names[:128]).encode())
    assert len(parse_manifest(data).requested().records) == 129
    data += b"".join(
        f'\n[[contributes.record_schemas]]\nname = "type_{i}"\nversion = 1\n'.encode()
        for i in range(127)
    )
    report = parse_manifest(data).requested()
    assert len(report.records) == 256
    assert RequestedPermissions.model_validate_json(report.model_dump_json()) == report
    with pytest.raises(ManifestError):
        parse_manifest(data + b'\n[[contributes.record_schemas]]\nname = "extra"\nversion = 1')
    for items in (names, names[:1] * 2):
        with pytest.raises(ManifestError):
            parse_manifest(BASE.replace(b'["experiment"]', json.dumps(items).encode()))


def test_check_never_connects_to_a_declared_host(monkeypatch: pytest.MonkeyPatch) -> None:
    def deny(*args: object) -> None:
        pytest.fail("offline validation must not make network requests")

    monkeypatch.setattr("socket.getaddrinfo", deny)
    monkeypatch.setattr("socket.socket.connect", deny)
    data = (
        BASE.replace(b'"python"', b'"http"')
        .replace(b"study:plugin", b"https://api.example.test/plugin")
        .replace(b"network = []", b'network = ["api.example.test"]')
    )
    http = parse_manifest(data)
    assert http.compatible("1.0.0") and not http.compatible("1.0.0.dev0")
    assert compare(http, parse_manifest(BASE)).runtime_changed


def test_opened_file_must_match_the_checked_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "plugin.toml"
    path.write_bytes(BASE)
    replacement = tmp_path / "replacement.toml"
    replacement.write_bytes(BASE.replace(b"org.mantle", b"org.other"))
    original_open = os.open

    def swap_before_open(target: Path, flags: int) -> int:
        assert target == path
        if os.name == "posix":
            assert flags & os.O_NOFOLLOW and flags & os.O_NONBLOCK
        replacement.replace(path)
        return original_open(target, flags)

    monkeypatch.setattr(os, "open", swap_before_open)
    with pytest.raises(ManifestError, match="changed"):
        read_manifest(path)


@pytest.mark.skipif(os.name != "posix", reason="POSIX symlink and FIFO")
def test_rejects_symbolic_links_and_special_files(tmp_path: Path) -> None:
    link = tmp_path / "link.toml"
    link.symlink_to(EXAMPLE)
    fifo = tmp_path / "pipe.toml"
    os.mkfifo(fifo)
    for path in [link, fifo]:
        with pytest.raises(ManifestError, match="regular"):
            read_manifest(path)


@pytest.mark.parametrize("record", [b"experiment", b"run_metric"])
def test_record_names_fit_the_registry_and_write_api(record: bytes) -> None:
    name = b"a" * 64
    assert name.decode() in parse_manifest(BASE.replace(record, name)).requested().records
    for invalid in [name + b"a", b"BadCase"]:
        with pytest.raises(ManifestError):
            parse_manifest(BASE.replace(record, invalid))
