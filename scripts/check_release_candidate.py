"""Verify prebuilt Mantle development artifacts and emit an unsigned JSON manifest."""

import argparse
import ast
import configparser
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from collections import Counter, deque
from email.parser import BytesParser
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]
ROLE_FILE = "mantle/core/roles.py"
WIRE_FILE = "mantle_protocol/_errors.py"
RELEASE_FILES = {
    "mantle/gateway/app.py": "src/mantle/gateway/app.py",
    "mantle/gateway/routes/research_reminders.py": "src/mantle/gateway/routes/research_reminders.py",
    "mantle/gateway/routes/research_rules.py": "src/mantle/gateway/routes/research_rules.py",
    "mantle/learning/visual_checker.py": "src/mantle/learning/visual_checker.py",
    "mantle/learning/check.js": "packages/mantle-visuals/src/check.js",
    "mantle/learning/visuals.js": "packages/mantle-visuals/src/visuals.js",
    "mantle/learning/visual_skill.md": "packages/mantle-visuals/skill/SKILL.md",
    ROLE_FILE: f"src/{ROLE_FILE}",
}
PROTOCOL_FILES = {
    f"mantle_protocol/{name}": f"packages/mantle-protocol/src/mantle_protocol/{name}"
    for name in ("__init__.py", "_codec.py", "_errors.py")
}
ASSET = re.compile(r"[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*\.(?:js|css|html|svg|woff2?)")
LOCAL_URL = re.compile(r"""['"`](/studio/[^'"\s`<>{}]+)['"`]""")
LEARNING = re.compile(r"learning-surface-([a-f0-9]{10})\.js")
BUDGET_LINE = re.compile(r"Studio initial shell \(gzip -9\): (\d+) bytes \(target < (\d+)\)")


class CandidateError(ValueError):
    """Fixed diagnostics containing only public release metadata."""


def run(
    command: list[str], cwd: Path, *, data: bytes | None = None, reason: str
) -> subprocess.CompletedProcess[bytes]:
    # The checks have no dependency on user configuration, tokens or a running service.
    env = {key: os.environ[key] for key in ("PATH", "SystemRoot") if key in os.environ}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        return subprocess.run(
            command,
            cwd=cwd,
            env=env,
            input=data or b"",
            capture_output=True,
            timeout=30,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        raise CandidateError(reason) from None


def verify_checkout(root: Path, commit: str) -> None:
    if not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", commit):
        raise CandidateError("Give the full lowercase Git commit ID.")
    head = run(["git", "rev-parse", "HEAD"], root, reason="Could not read Git HEAD.")
    if head.stdout.strip() != commit.encode("ascii"):
        raise CandidateError("The Git checkout does not match the requested commit.")
    status = run(
        ["git", "status", "--porcelain=v1", "--untracked-files=all"],
        root,
        reason="Could not check the Git working tree.",
    )
    if status.stdout:
        raise CandidateError("The candidate worktree has staged, modified or untracked files.")


def constant(source: bytes, name: str) -> str | int:
    for statement in ast.parse(source).body:
        value: ast.expr | None
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target, value = statement.targets[0], statement.value
        elif isinstance(statement, ast.AnnAssign):
            target, value = statement.target, statement.value
        else:
            continue
        if isinstance(target, ast.Name) and target.id == name and isinstance(value, ast.Constant):
            if type(value.value) in (int, str):
                return cast(str | int, value.value)
    raise CandidateError(f"Missing or invalid packaged constant {name}.")


def migration_head(root: Path) -> str:
    try:
        config = Config(str(root / "alembic.ini"))
        heads = ScriptDirectory.from_config(config).get_heads()
    except (CommandError, ImportError, OSError, ValueError):
        raise CandidateError("Could not inspect the Alembic migration graph.") from None
    if len(heads) != 1 or not re.fullmatch(r"[a-z0-9]{4,12}", heads[0]):
        raise CandidateError("Expected a single Alembic migration head.")
    return heads[0]


def digest(data: bytes) -> dict[str, Any]:
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def text_bytes(data: bytes) -> bytes:
    # The build uses text-mode writes on some platforms.
    return data.replace(b"\r\n", b"\n")


def project(path: Path) -> dict[str, Any]:
    return dict(tomllib.loads(path.read_text(encoding="utf-8"))["project"])


def verify_wheel(
    path: Path,
    root: Path,
    expected: dict[str, Any],
    files: dict[str, str],
    *,
    values: dict[str, tuple[str, str | int]] | None = None,
    protocol_version: str | None = None,
    sdk: bool = False,
) -> dict[str, Any]:
    distribution = expected["name"]
    expected_version = Version(expected["version"])
    try:
        name, version, _, tags = parse_wheel_filename(path.name)
        if name != canonicalize_name(distribution) or version != expected_version:
            raise CandidateError(f"Unexpected wheel name or version for {distribution}.")
        archive_bytes = path.read_bytes()
        # Verify and hash the same snapshot. Do not extract archive member paths.
        with zipfile.ZipFile(BytesIO(archive_bytes)) as wheel:
            names = Counter(wheel.namelist())
            if any(count != 1 for count in names.values()):
                raise CandidateError(f"Duplicate archive members in the {distribution} wheel.")
            metadata = [name for name in names if name.endswith(".dist-info/METADATA")]
            if len(metadata) != 1:
                raise CandidateError(
                    f"Expected one metadata directory in the {distribution} wheel."
                )
            folder = metadata[0].removesuffix("/METADATA")
            if not {folder + "/WHEEL", folder + "/RECORD"} <= names.keys():
                raise CandidateError(f"Missing wheel installation metadata for {distribution}.")
            format_info = BytesParser().parsebytes(wheel.read(folder + "/WHEEL"))
            if format_info.get("Wheel-Version") != "1.0" or set(format_info.get_all("Tag", [])) != {
                str(tag) for tag in tags
            }:
                raise CandidateError(
                    f"Unexpected wheel format or platform tags for {distribution}."
                )
            info = BytesParser().parsebytes(wheel.read(metadata[0]))
            if (
                canonicalize_name(info.get("Name", "")) != name
                or Version(info.get("Version", "")) != expected_version
                or info.get("Requires-Python") != expected["requires-python"]
            ):
                raise CandidateError(f"Unexpected packaged metadata for {distribution}.")
            if protocol_version is not None:
                requirements = map(Requirement, info.get_all("Requires-Dist", []))
                if not any(
                    requirement.name == "mantle-protocol"
                    and requirement.marker is None
                    and Version(protocol_version) in requirement.specifier
                    for requirement in requirements
                ):
                    raise CandidateError(
                        "The gateway wheel does not require the candidate protocol."
                    )
                entries = configparser.ConfigParser(interpolation=None)
                entries.read_string(wheel.read(folder + "/entry_points.txt").decode("utf-8"))
                if dict(entries["console_scripts"]) != expected["scripts"]:
                    raise CandidateError(
                        "The gateway wheel console scripts differ from the checkout."
                    )
            for member, source in files.items():
                if text_bytes(wheel.read(member)) != text_bytes((root / source).read_bytes()):
                    raise CandidateError(f"The packaged {member} differs from the checkout.")
            for member, (key, wanted) in (values or {}).items():
                if constant(wheel.read(member), key) != wanted:
                    raise CandidateError(f"The packaged {key} differs from the candidate.")
            if sdk:
                # Child Python imports only the source-checked SDK, with no site packages.
                if {name for name in names if name.startswith("mantle_sdk/")} != files.keys():
                    raise CandidateError("Unexpected package contents in the SDK wheel.")
                verify_sdk_commands(archive_bytes)
    except CandidateError:
        raise
    except (OSError, KeyError, SyntaxError, ValueError, zipfile.BadZipFile, configparser.Error):
        raise CandidateError(f"Invalid or incomplete {distribution} wheel.") from None
    return {
        "version": str(expected_version),
        "requires_python": info["Requires-Python"],
        **digest(archive_bytes),
    }


def verify_sdk_commands(archive_bytes: bytes) -> None:
    with tempfile.TemporaryDirectory() as directory:
        cwd = Path(directory)
        archive = cwd / "candidate.whl"
        archive.write_bytes(archive_bytes)
        code = (
            "import pathlib,runpy,sys; pathlib.Path.home=classmethod(lambda cls: cls.cwd()); "
            "archive=sys.argv.pop(1); sys.path.insert(0,archive); "
            "runpy.run_module('mantle_sdk',run_name='__main__')"
        )
        for group, command, option in (
            ("docs", "onboarding", b"--json"),
            ("reminder", "set", b"--after"),
        ):
            reason = f"The SDK wheel cannot show help for {group} {command}."
            result = run(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    "-X",
                    "utf8",
                    "-c",
                    code,
                    str(archive),
                    group,
                    command,
                    "--help",
                ],
                cwd,
                reason=reason,
            )
            if option not in result.stdout or f"{group} {command}".encode() not in result.stdout:
                raise CandidateError(reason)


class HTMLAssets(HTMLParser):
    def __init__(self, page: str) -> None:
        super().__init__()
        self.urls: list[str] = []
        self.feed(page)
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.urls.extend(
            value
            for key, value in attrs
            if key in ("src", "href") and value and value.startswith(("/studio/", "./"))
        )


def studio_files(dist: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    references: dict[str, set[str]] = {}
    tags: list[tuple[str, str]] = []
    pending = deque(["index.html"])
    while pending:
        name = pending.popleft()
        if name in files:
            continue
        path = dist / name
        if path.resolve() != path or not path.is_file():
            raise CandidateError(
                "A referenced Studio asset is missing or resolves outside its path."
            )
        data = path.read_bytes()
        files[name] = data
        urls: list[str] = []
        if path.suffix == ".html":
            urls = HTMLAssets(data.decode()).urls
        elif path.suffix == ".js":
            urls = LOCAL_URL.findall(data.decode())
        linked = references[name] = set()
        for url in urls:
            path_part = urlsplit(url).path
            if path_part.startswith("/studio/"):
                target = path_part.removeprefix("/studio/")
            else:
                target = (Path(name).parent / path_part.removeprefix("./")).as_posix()
            query = urlsplit(url).query
            cache_tag = re.fullmatch(r"v=([a-f0-9]{10,64})", query)
            if not ASSET.fullmatch(target) or (query.startswith("v=") and not cache_tag):
                raise CandidateError("Invalid Studio asset reference or cache tag.")
            linked.add(target)
            pending.append(target)
            if cache_tag:
                tags.append((target, cache_tag[1]))

    learning = [name for name in references.get("app.js", ()) if LEARNING.fullmatch(name)]
    if len(learning) != 1:
        raise CandidateError("Expected one content-tagged Studio learning chunk.")
    tags.append((learning[0], learning[0].removeprefix("learning-surface-").removesuffix(".js")))
    for parent, required in (
        ("index.html", {"boot.js", "app.js", "app.css"}),
        ("app.js", {"memory-access.js", "connectors.js"}),
        (learning[0], {"visual-player.html"}),
        ("visual-player.html", {"visual-player.js"}),
    ):
        if not required <= references.get(parent, set()):
            raise CandidateError(f"Studio asset links are incomplete in {parent}.")
    for name, tag in tags:
        data = files[name]
        if not any(
            hashlib.sha256(raw).hexdigest().startswith(tag) for raw in (data, text_bytes(data))
        ):
            raise CandidateError(f"Studio asset content does not match the cache tag for {name}.")
    return files


def verify_studio(root: Path, dist: Path) -> dict[str, Any]:
    files = studio_files(dist.resolve())
    with tempfile.TemporaryDirectory() as directory:
        cwd = Path(directory)
        shutil.copyfile(root / "clients/studio/bundle-budget.mjs", cwd / "bundle-budget.mjs")
        for name, data in files.items():
            asset = cwd / "dist" / name
            asset.parent.mkdir(parents=True, exist_ok=True)
            asset.write_bytes(data)
        budget = run(
            ["node", "bundle-budget.mjs"],
            cwd,
            reason="Studio's existing initial-shell budget check failed.",
        )
        lines = BUDGET_LINE.findall(budget.stdout.decode())
        if len(lines) != 1:
            raise CandidateError("Studio's budget check did not return one gzip measurement.")
        total, limit = map(int, lines[0])
        if total >= limit:
            raise CandidateError("The Studio initial shell exceeded its budget.")
        for name, data in files.items():
            if name.endswith(".js"):
                mode = "commonjs" if name in ("app.js", "boot.js", "visual-player.js") else "module"
                run(
                    ["node", "--input-type=" + mode, "--check"],
                    cwd,
                    data=data,
                    reason=f"JavaScript syntax check failed for {name}.",
                )
    return {
        "initial_gzip_bytes": total,
        "exclusive_limit_bytes": limit,
        "files": {key: digest(value) for key, value in sorted(files.items())},
    }


def collect(
    root: Path, commit: str, gateway_path: Path, protocol_path: Path, sdk_path: Path, dist: Path
) -> dict[str, Any]:
    verify_checkout(root, commit)
    revision = migration_head(root)
    protocol = project(root / "packages/mantle-protocol/pyproject.toml")
    wire = constant((root / PROTOCOL_FILES[WIRE_FILE]).read_bytes(), "VERSION")
    if type(wire) is not int or wire < 1:
        raise CandidateError("Invalid checkout device protocol version.")
    sdk_root = root / "packages/mantle-sdk/src/mantle_sdk"
    sdk_files = {
        path.relative_to(sdk_root.parent).as_posix(): path.relative_to(root).as_posix()
        for path in sdk_root.rglob("*")
        if path.is_file() and (path.suffix == ".py" or path.name == "py.typed")
    }
    if (
        not {"mantle_sdk/__main__.py", "mantle_sdk/_cli.py", "mantle_sdk/_client.py"}
        <= sdk_files.keys()
    ):
        raise CandidateError("The checkout is missing required SDK modules.")
    wheels = {
        "mantle": verify_wheel(
            gateway_path,
            root,
            project(root / "pyproject.toml"),
            RELEASE_FILES,
            values={ROLE_FILE: ("SCHEMA_HEAD", revision)},
            protocol_version=protocol["version"],
        ),
        "mantle-protocol": verify_wheel(
            protocol_path,
            root,
            protocol,
            PROTOCOL_FILES,
            values={WIRE_FILE: ("VERSION", wire)},
        ),
        "mantle-sdk": verify_wheel(
            sdk_path,
            root,
            project(root / "packages/mantle-sdk/pyproject.toml"),
            sdk_files,
            sdk=True,
        ),
    }
    studio = verify_studio(root, dist)
    verify_checkout(root, commit)
    return {
        "format_version": 1,
        "classification": "development-candidate",
        "signature": "unsigned",
        "commit": commit,
        "lock_sha256": digest((root / "uv.lock").read_bytes())["sha256"],
        "migration_head": revision,
        "device_protocol": wire,
        "wheels": wheels,
        "studio": studio,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--gateway-wheel", required=True, type=Path)
    parser.add_argument("--protocol-wheel", required=True, type=Path)
    parser.add_argument("--sdk-wheel", required=True, type=Path)
    parser.add_argument("--studio-dist", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        result = collect(
            ROOT,
            args.commit,
            args.gateway_wheel,
            args.protocol_wheel,
            args.sdk_wheel,
            args.studio_dist,
        )
    except CandidateError as exc:
        print(f"Candidate check failed: {exc}", file=sys.stderr)
        return 1
    except (OSError, SyntaxError, TypeError, ValueError, KeyError):
        print("Candidate check failed: missing or invalid checkout or artifact.", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
