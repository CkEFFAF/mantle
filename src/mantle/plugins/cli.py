"""Inspect a plugin manifest without loading the plugin."""

import argparse
import json
import sys
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

from .manifest import ManifestError, compare, read_manifest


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
    args = parser.parse_args(argv)
    server = args.server_version if args.server_version is not None else version("mantle")
    try:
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
