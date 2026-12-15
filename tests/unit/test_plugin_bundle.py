"""Canonical offline bundle format, publisher checks and refusal paths."""

import hashlib
import io
import json
import os
import zipfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

from mantle.plugins.bundle import MAX_BUNDLE, _archive, _index, inspect_bundle, pack
from mantle.plugins.cli import main
from mantle.plugins.manifest import ManifestError
from mantle.plugins.project import scaffold


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "hello"
    scaffold("org.example.hello", root, True)
    return root


def signing_key(path: Path) -> str:
    key = Ed25519PrivateKey.generate()
    path.write_bytes(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    path.chmod(0o600)
    return hashlib.sha256(key.public_key().public_bytes_raw()).hexdigest()


def contents(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def test_signed_build_is_repeatable_and_requires_an_independent_pin(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    key = project / "signing.pem"
    pin = signing_key(key)
    (project / ".env").write_text("private-value")
    (project / "not-used.py").write_text("private-value")
    output = project / "plugin.mpk"
    assert main(["pack", str(project), "--key", str(key)]) == 0
    packed = json.loads(capsys.readouterr().out)
    payload = output.read_bytes()
    assert payload == pack(project, key)
    assert b"private-value" not in payload and key.read_bytes() not in payload
    assert packed["sha256"] == hashlib.sha256(payload).hexdigest()
    assert packed["fingerprint"] == pin and packed["signed"] and not packed["installed"]
    assert set(contents(payload)) == {
        "hello.py",
        "panel.html",
        "mantle-plugin.toml",
        "checksums.json",
        "signature.ed25519",
    }
    assert main(["pack", str(project), "--key", str(key)]) == 2
    assert output.read_bytes() == payload
    args = ["verify", str(output)]
    assert main(args + ["--fingerprint", pin]) == 0
    valid = json.loads(capsys.readouterr().out)
    assert valid["compatible"] and valid["accepted"]
    for options in (
        [],
        ["--allow-unsigned"],
        ["--fingerprint", "0" * 64],
        ["--fingerprint", pin, "--server-version", "2.0"],
    ):
        assert main(args + options) == 1
        assert not json.loads(capsys.readouterr().out)["accepted"]


def test_unsigned_requires_development_opt_in(tmp_path: Path) -> None:
    root = tmp_path / "example"
    scaffold("org.mantle.sample", root, False)
    path = tmp_path / "example.mpk"
    assert main(["pack", str(root), "--unsigned", "--output", str(path)]) == 0
    assert set(contents(path.read_bytes())) == {"hello.py", "mantle-plugin.toml", "checksums.json"}
    assert main(["verify", str(path)]) == 1
    assert main(["verify", str(path), "--allow-unsigned"]) == 0
    assert main(["verify", str(path), "--fingerprint", "0" * 64]) == 1


def test_checksum_replacement_cannot_forge_a_signature(project: Path, tmp_path: Path) -> None:
    key = tmp_path / "key"
    pin = signing_key(key)
    files = contents(pack(project, key))
    signature = files.pop("signature.ed25519")
    files.pop("checksums.json")
    files["hello.py"] += b"\n# edited\n"
    files["checksums.json"] = _index(files)
    changed = inspect_bundle(_archive(files))
    assert not changed.matches(pin)
    for item in (signature, signature[:-1], signature[:-1] + bytes([signature[-1] ^ 1])):
        with pytest.raises(ManifestError):
            inspect_bundle(_archive({**files, "signature.ed25519": item}))


def test_invalid_content_metadata_and_member_names_are_refused(project: Path) -> None:
    raw = pack(project, None)
    original = contents(raw)
    for payload in (
        raw[:-12],
        b"invalid" + raw,
        raw + b"garbage",
        b"A" * (MAX_BUNDLE + 1),
        _archive({**original, "hello.py": b"pass"}),
    ):
        with pytest.raises(ManifestError):
            inspect_bundle(payload)
    original.pop("checksums.json")
    for change in (
        {"unlisted.txt": b"unexpected"},
        {"../hello": b"unexpected"},
        {"hidden\\extra": b"unexpected"},
        {"hello.py": b"plugin = None"},
        {"hello.py": original["hello.py"].replace(b"hello.greet", b"other.tool")},
        {"panel.html": b""},
    ):
        items = original | change
        with pytest.raises(ManifestError):
            inspect_bundle(_archive(items | {"checksums.json": _index(items)}))


def test_invalid_keys_and_malformed_inputs_do_not_create_output(
    project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    key = tmp_path / "key"
    key.write_bytes(b"invalid-private-value")
    assert main(["pack", str(project), "--key", str(key)]) == 2
    assert main(["verify", str(key), "--allow-unsigned"]) == 2
    assert "invalid-private-value" not in capsys.readouterr().err
    signing_key(key)
    if os.name == "posix":
        key.chmod(0o644)
        assert main(["pack", str(project), "--key", str(key)]) == 2
    (project / "panel.html").write_bytes(key.read_bytes())
    assert main(["pack", str(project), "--unsigned"]) == 2
    assert not (project / "plugin.mpk").exists()


def test_pack_and_verify_never_execute_source(project: Path, tmp_path: Path) -> None:
    marker = tmp_path / "marker"
    with (project / "hello.py").open("a", encoding="utf-8") as out:
        out.write(f"\nopen({str(marker)!r},'w').close()\n")
    assert inspect_bundle(pack(project, None)).manifest.id == "org.example.hello"
    assert not marker.exists()
