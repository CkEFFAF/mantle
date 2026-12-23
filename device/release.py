"""Build and sign the client release the server hands to connected devices (m15 §4).

    python device/release.py --key ~/.local/share/mantle-release/client-signing.key --out DIR

The key is made once with ``--new-key`` and stays on the release machine. Its public half is
``KEYS`` in ``mantle_device.update``; a device takes only releases signed by one of those.
"""

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parent
PROTOCOL = ROOT.parent / "packages/mantle-protocol"
MAX_BYTES = 700_000
_NEED = re.compile(
    r"([A-Za-z0-9_.-]+)(?:\[[^]]*\])?>=([0-9.]+)(?:,<([0-9.]+))?"
    r"(?:\s*;\s*sys_platform\s*==\s*'([a-z0-9]+)')?"
)


def needs(*projects: Path) -> list[list[object]]:
    """[name, at least, below, platform] for every third-party requirement."""
    found: list[list[object]] = []
    for project in projects:
        about = tomllib.loads((project / "pyproject.toml").read_text("utf-8"))["project"]
        for line in about.get("dependencies", []):
            match = _NEED.fullmatch(line.strip())
            if match is None:
                raise SystemExit(f"Write this requirement as name>=X,<Y: {line}")
            name, low, high, system = match.groups()
            if name.startswith("mantle-"):
                continue
            numbers = [[int(n) for n in v.split(".")] if v else None for v in (low, high)]
            found.append([name, *numbers, system])
    return found


def sign(key: Ed25519PrivateKey, version: str, wheels: list[Path], out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    if sum(w.stat().st_size for w in wheels) > MAX_BYTES:
        raise SystemExit("The release does not fit in one device frame")
    manifest = json.dumps(
        {
            "version": version,
            "python": [3, 12],
            "requires": needs(ROOT, PROTOCOL),
            "sha256": [hashlib.sha256(w.read_bytes()).hexdigest() for w in wheels],
        }
    ).encode()
    release = {
        "version": version,
        "manifest": base64.b64encode(manifest).decode(),
        "signature": base64.b64encode(key.sign(manifest)).decode(),
        "wheels": [base64.b64encode(w.read_bytes()).decode() for w in wheels],
    }
    (out / "client.json").write_text(json.dumps(release), "utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--new-key", action="store_true")
    args = parser.parse_args()
    path = args.key.expanduser()
    if args.new_key:
        key = Ed25519PrivateKey.generate()
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as file:
            file.write(key.private_bytes_raw())
    else:
        key = Ed25519PrivateKey.from_private_bytes(path.read_bytes())
    print("public key", base64.b64encode(key.public_key().public_bytes_raw()).decode())
    if args.out is None:
        return
    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    with tempfile.TemporaryDirectory() as folder:
        for project in (ROOT, PROTOCOL):
            subprocess.run(["uv", "build", "--wheel", "-q", "-o", folder, str(project)], check=True)
        sign(key, version, sorted(Path(folder).glob("*.whl")), args.out)
    print("client", version, (args.out / "client.json").stat().st_size, "bytes")


if __name__ == "__main__":
    sys.exit(main())
