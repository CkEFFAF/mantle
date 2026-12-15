"""Check declarations, scaffold a project or explicitly run trusted local tests."""

import argparse
import json
import sys
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

from .builder import build, render
from .bundle import MAX_BUNDLE, inspect_bundle, pack
from .manifest import ManifestError, compare, read_manifest, read_regular
from .project import run_tests, scaffold, write_new


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mantle-plugin")
    actions = parser.add_subparsers(dest="command", required=True)
    check = actions.add_parser(
        "check", help="Validate declarations without installing or executing code"
    )
    check.add_argument("path", nargs="?", type=Path, default=Path("mantle-plugin.toml"))
    check.add_argument(
        "--server-version", help="Target Mantle version (default: installed package)"
    )
    check.add_argument("--previous", type=Path, help="Previous manifest to compare with")
    new = actions.add_parser("new", help="Create a new Python project without overwriting files")
    new.add_argument("id")
    new.add_argument("--directory", type=Path)
    new.add_argument("--panel", action="store_true", help="Include an inert HTML template")
    generate = actions.add_parser(
        "build", help="Generate a Python manifest without importing the plugin"
    )
    generate.add_argument("project", nargs="?", type=Path, default=Path("."))
    group = generate.add_mutually_exclusive_group()
    group.add_argument("--output", type=Path, help="Write a new file instead of stdout")
    group.add_argument("--check", action="store_true", help="Require an up-to-date manifest")
    test = actions.add_parser(
        "test", help="Run trusted local test_plugin.py in a child process (not sandboxed)"
    )
    test.add_argument("project", nargs="?", type=Path, default=Path("."))
    package = actions.add_parser("pack", help="Pack a checked Python project into a new .mpk")
    package.add_argument("project", nargs="?", type=Path, default=Path("."))
    package.add_argument("--output", type=Path)
    signer = package.add_mutually_exclusive_group(required=True)
    signer.add_argument("--key", type=Path, help="Local Ed25519 PEM private key")
    signer.add_argument(
        "--unsigned", action="store_true", help="Explicitly build a development-only bundle"
    )
    verify = actions.add_parser("verify", help="Verify contents and match a publisher fingerprint")
    verify.add_argument("path", type=Path)
    verify.add_argument("--server-version")
    trust = verify.add_mutually_exclusive_group()
    trust.add_argument("--fingerprint", help="Expected SHA-256 of the raw Ed25519 public key")
    trust.add_argument(
        "--allow-unsigned", action="store_true", help="Accept only unsigned local bundles"
    )
    args = parser.parse_args(argv)
    try:
        if args.command == "new":
            scaffold(args.id, args.directory or Path(args.id), args.panel)
            return 0
        if args.command == "build":
            project = build(args.project, check=args.check)
            data = render(project.manifest)
            if args.output:
                write_new(args.output, data)
            elif not args.check:
                print(data.decode("utf-8"), end="")
            return 0
        if args.command == "test":
            return run_tests(args.project)
        if args.command in ("pack", "verify"):
            if args.command == "pack":
                data = pack(args.project, args.key)
                info = inspect_bundle(data)
                write_new(args.output or args.project / "plugin.mpk", data)
                status = 0
                checks = {}
            else:
                info = inspect_bundle(read_regular(args.path, MAX_BUNDLE))
                compatible = info.manifest.compatible(
                    args.server_version if args.server_version is not None else version("mantle")
                )
                accepted = info.matches(args.fingerprint, args.allow_unsigned)
                checks = {"compatible": compatible, "accepted": accepted and compatible}
                status = 0 if accepted and compatible else 1
            print(
                json.dumps(
                    {
                        "id": info.manifest.id,
                        "version": info.manifest.version,
                        "sha256": info.sha256,
                        "fingerprint": info.fingerprint,
                        "signed": info.fingerprint is not None,
                        "installed": False,
                        **checks,
                    },
                    sort_keys=True,
                )
            )
            return status
        server = args.server_version if args.server_version is not None else version("mantle")
        manifest = read_manifest(args.path)
        previous = read_manifest(args.previous) if args.previous else None
        diff = compare(manifest, previous)
        compatible = manifest.compatible(server)
    except ManifestError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "id": manifest.id,
                "version": manifest.version,
                "runtime": manifest.runtime.kind,
                "server_version": server,
                "compatible": compatible,
                "requested": manifest.requested().model_dump(mode="json"),
                "changes": asdict(diff),
                "installed": False,
            },
            sort_keys=True,
        )
    )
    return 0 if compatible else 1


if __name__ == "__main__":
    sys.exit(main())
