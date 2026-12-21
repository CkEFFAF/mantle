from dataclasses import dataclass
from pathlib import Path
from random import Random
from subprocess import CompletedProcess
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from scripts import check_release_candidate as candidate

COMMIT = "a" * 40
SDK_ROOT = Path("packages/mantle-sdk/src")


@dataclass
class Sample:
    root: Path
    dist: Path
    gateway: Path
    protocol: Path
    sdk: Path

    def check(self):
        return candidate.collect(
            self.root, COMMIT, self.gateway, self.protocol, self.sdk, self.dist
        )


def write(path: Path, value: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(value)


def build_wheel(path: Path, root: Path, project: str, files: dict[str, str]) -> None:
    spec = candidate.project(root / project)
    name, release = spec["name"], spec["version"]
    metadata = f"{name.replace('-', '_')}-{release}.dist-info"
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr(
            f"{metadata}/METADATA",
            f"Metadata-Version: 2.4\nName: {name}\nVersion: {release}\n"
            f"Requires-Python: {spec['requires-python']}\n"
            + "".join(f"Requires-Dist: {item}\n" for item in spec.get("dependencies", [])),
        )
        archive.writestr(
            f"{metadata}/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
        )
        archive.writestr(f"{metadata}/RECORD", "")
        if spec.get("scripts"):
            archive.writestr(
                f"{metadata}/entry_points.txt",
                "[console_scripts]\n"
                + "".join(f"{key}={value}\n" for key, value in spec["scripts"].items()),
            )
        for filename, source in files.items():
            archive.writestr(filename, (root / source).read_bytes())


def sdk_files(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root / SDK_ROOT).as_posix(): path.relative_to(root).as_posix()
        for path in (root / SDK_ROOT / "mantle_sdk").iterdir()
        if path.is_file()
    }


def add_studio(dist: Path, *, css: bytes = b"body {color: black;}\n") -> None:
    write(dist / "visual-player.js", b"const playing = true;\n")
    visual_tag = candidate.digest((dist / "visual-player.js").read_bytes())["sha256"][:12]
    visual = f'<script src="./visual-player.js?v={visual_tag}"></script>\n'.encode()
    write(dist / "visual-player.html", visual)
    frame_tag = candidate.digest(visual)["sha256"][:10]
    learning = f'export const pane = "/studio/visual-player.html?v={frame_tag}";\n'.encode()
    learning_tag = candidate.digest(learning)["sha256"][:10]
    write(dist / f"learning-surface-{learning_tag}.js", learning)
    write(dist / "connectors.js", b"export const mount = () => {};\n")
    write(dist / "memory-access.js", b"export const mount = () => {};\n")
    write(
        dist / "app.js",
        (
            f"const load = () => import('/studio/learning-surface-{learning_tag}.js');\n"
            "const modules = ['/studio/connectors.js', '/studio/memory-access.js'];\n"
        ).encode(),
    )
    write(dist / "boot.js", b"const booted = true;\n")
    write(dist / "app.css", css)
    write(
        dist / "index.html",
        b'<link href="/studio/app.css"><script src="/studio/boot.js"></script>'
        b'<script src="/studio/app.js"></script>',
    )


@pytest.fixture
def artifacts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Sample:
    root = tmp_path / "checkout"
    output = tmp_path / "artifacts"
    output.mkdir()
    for file in (
        "pyproject.toml",
        "alembic.ini",
        "packages/mantle-sdk/pyproject.toml",
        "packages/mantle-protocol/pyproject.toml",
        "clients/studio/bundle-budget.mjs",
        *candidate.RELEASE_FILES.values(),
        *candidate.PROTOCOL_FILES.values(),
        *sdk_files(candidate.ROOT).values(),
    ):
        write(root / file, (candidate.ROOT / file).read_bytes())
    write(
        root / "migrations/versions/0001_sample.py",
        b'revision = "0001"\ndown_revision = None\nbranch_labels = None\ndepends_on = None\n',
    )
    write(root / "src/mantle/core/roles.py", b'SCHEMA_HEAD = "0001"\n')
    write(root / "uv.lock", b"version = 1\n")
    paths = {
        src: output / f"{spec['name'].replace('-', '_')}-{spec['version']}-py3-none-any.whl"
        for src in (
            "pyproject.toml",
            "packages/mantle-protocol/pyproject.toml",
            "packages/mantle-sdk/pyproject.toml",
        )
        if (spec := candidate.project(root / src))
    }
    gateway, protocol, sdk = paths.values()
    build_wheel(gateway, root, "pyproject.toml", candidate.RELEASE_FILES)
    build_wheel(protocol, root, "packages/mantle-protocol/pyproject.toml", candidate.PROTOCOL_FILES)
    build_wheel(sdk, root, "packages/mantle-sdk/pyproject.toml", sdk_files(root))
    dist = output / "studio"
    add_studio(dist)

    real = candidate.run

    def commands(command, cwd, **kwargs):
        if command[:2] == ["git", "rev-parse"]:
            return CompletedProcess(command, 0, (COMMIT + "\n").encode(), b"")
        if command[:2] == ["git", "status"]:
            return CompletedProcess(command, 0, b"", b"")
        return real(command, cwd, **kwargs)

    monkeypatch.setattr(candidate, "run", commands)
    return Sample(root, dist, gateway, protocol, sdk)


def test_offline_checks_emit_reproducible_unsigned_evidence(artifacts: Sample) -> None:
    manifest = artifacts.check()
    assert manifest == artifacts.check()
    assert manifest["classification"] == "development-candidate"
    assert manifest["signature"] == "unsigned"
    assert manifest["commit"] == COMMIT and manifest["migration_head"] == "0001"
    assert manifest["device_protocol"] == 4
    assert (
        manifest["wheels"]["mantle-sdk"]["sha256"]
        == candidate.digest(artifacts.sdk.read_bytes())["sha256"]
    )
    assert manifest["studio"]["initial_gzip_bytes"] < manifest["studio"]["exclusive_limit_bytes"]
    assert "visual-player.js" in manifest["studio"]["files"]
    assert str(artifacts.root) not in str(manifest) and str(artifacts.dist) not in str(manifest)


def test_dirty_or_mismatched_checkout_fails_before_artifact_access(monkeypatch, tmp_path):
    commands = []

    def dirty(command, cwd, **kwargs):
        commands.append(command[:2])
        result = COMMIT.encode() if command[:2] == ["git", "rev-parse"] else b" M filename"
        return CompletedProcess(command, 0, result, b"")

    monkeypatch.setattr(candidate, "run", dirty)
    with pytest.raises(candidate.CandidateError, match="does not match"):
        candidate.verify_checkout(tmp_path, "b" * 40)
    assert commands == [["git", "rev-parse"]]
    with pytest.raises(candidate.CandidateError, match="untracked files"):
        candidate.verify_checkout(tmp_path, COMMIT)


def test_multiple_migration_heads_fail(artifacts: Sample) -> None:
    write(
        artifacts.root / "migrations/versions/0002_separate.py",
        b'revision = "0002"\ndown_revision = None\nbranch_labels = None\ndepends_on = None\n',
    )
    with pytest.raises(candidate.CandidateError, match="single Alembic migration head"):
        artifacts.check()


@pytest.mark.parametrize(
    "problem, expected",
    [
        ("schema", "SCHEMA_HEAD"),
        ("visual", "incomplete mantle wheel"),
        ("metadata", "packaged metadata"),
        ("sdk_help", "show help for reminder set"),
    ],
)
def test_old_or_incomplete_wheels_fail(artifacts: Sample, problem: str, expected: str) -> None:
    files = dict(candidate.RELEASE_FILES)
    project = "pyproject.toml"
    if problem == "schema":
        write(artifacts.root / files[candidate.ROLE_FILE], b'SCHEMA_HEAD = "0093"\n')
    elif problem == "visual":
        del files["mantle/learning/check.js"]
    elif problem == "metadata":
        path = artifacts.root / project
        original = path.read_text(encoding="utf-8")
        replacement = original.replace('requires-python = ">=3.12"', 'requires-python = ">=3.11"')
        path.write_text(replacement, encoding="utf-8")
        with pytest.raises(candidate.CandidateError, match=expected):
            artifacts.check()
        return
    else:
        cli = artifacts.root / SDK_ROOT / "mantle_sdk/_cli.py"
        cli.write_text(
            cli.read_text(encoding="utf-8").replace('"set", help="wake', '"old", help="wake'),
            encoding="utf-8",
        )
        build_wheel(
            artifacts.sdk,
            artifacts.root,
            "packages/mantle-sdk/pyproject.toml",
            sdk_files(artifacts.root),
        )
        with pytest.raises(candidate.CandidateError, match=expected):
            artifacts.check()
        return
    build_wheel(artifacts.gateway, artifacts.root, project, files)
    with pytest.raises(candidate.CandidateError, match=expected):
        artifacts.check()


def test_missing_lazy_assets_and_wrong_cache_tags_fail(artifacts: Sample) -> None:
    player = artifacts.dist / "visual-player.js"
    player.unlink()
    with pytest.raises(candidate.CandidateError, match="referenced Studio asset is missing"):
        candidate.studio_files(artifacts.dist)
    write(player, b"const replacement = true;")
    with pytest.raises(candidate.CandidateError, match="cache tag for visual-player.js"):
        candidate.studio_files(artifacts.dist)


def test_production_budget_rejects_an_oversized_sample(artifacts: Sample) -> None:
    add_studio(artifacts.dist, css=Random(4).randbytes(320_000).hex().encode("ascii"))
    with pytest.raises(candidate.CandidateError, match="initial-shell budget check failed"):
        candidate.verify_studio(artifacts.root, artifacts.dist)
