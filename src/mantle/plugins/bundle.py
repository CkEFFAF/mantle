"""Canonical v1 development bundles. Verification never extracts or imports files."""

import hashlib
import hmac
import io
import json
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from mantle.core.secrets import SecretError, read_secret_file

from .builder import build, from_source, module_name, render
from .manifest import MAX_MANIFEST_BYTES, Manifest, ManifestError, parse_manifest, read_regular

MAX_BUNDLE = 1024 * 1024
_MANIFEST = "mantle-plugin.toml"
_PANEL = "panel.html"
_INDEX = "checksums.json"
_SIGNATURE = "signature.ed25519"
_DOMAIN = b"mantle.mpk.v1\0"


@dataclass(frozen=True)
class Inspected:
    manifest: Manifest
    fingerprint: str | None
    sha256: str

    def matches(self, expected: str | None, allow_unsigned: bool = False) -> bool:
        if self.fingerprint is None:
            return expected is None and allow_unsigned
        return (
            expected is not None
            and expected.isascii()
            and hmac.compare_digest(expected, self.fingerprint)
        )


def _index(files: dict[str, bytes]) -> bytes:
    checksums = {name: hashlib.sha256(payload).hexdigest() for name, payload in files.items()}
    data = {"files": checksums, "version": 1}
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode("ascii")


def _archive(files: dict[str, bytes]) -> bytes:
    destination = io.BytesIO()
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_STORED) as archive:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, files[name])
    return destination.getvalue()


def _sign(path: Path, data: bytes) -> bytes:
    try:
        secret = read_secret_file(path, max_bytes=4097).get_secret_value()
        if len(secret) > 4096:
            raise ValueError
        key = load_pem_private_key(secret, password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError
    except (SecretError, TypeError, ValueError, UnsupportedAlgorithm):
        raise ManifestError("Expected a protected Ed25519 PEM signing key") from None
    return key.public_key().public_bytes_raw() + key.sign(_DOMAIN + data)


def pack(root: Path, key: Path | None) -> bytes:
    """Include only the verified source snapshot and the optional single named panel."""
    project = build(root, check=True)
    files = {_MANIFEST: render(project.manifest), project.filename: project.source}
    panels = project.manifest.contributes.panels
    if len(panels) > 1:
        raise ManifestError("Development bundles support one panel")
    if panels:
        files[_PANEL] = read_regular(root / _PANEL, MAX_MANIFEST_BYTES)
    if any(b"PRIVATE KEY-----" in payload for payload in files.values()):
        raise ManifestError("Remove private key material before packaging")
    files[_INDEX] = _index(files)
    if key is not None:
        files[_SIGNATURE] = _sign(key, files[_INDEX])
    return _archive(files)


def _members(data: bytes) -> dict[str, bytes]:
    if len(data) > MAX_BUNDLE:
        raise ManifestError("Bundle exceeds 1 MiB")
    contents: dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        members = archive.infolist()
        if not 3 <= len(members) <= 5:
            raise ManifestError("Invalid bundle member count")
        for member in members:
            if (
                member.filename in contents
                or member.filename != member.orig_filename
                or not member.filename.isascii()
                or "/" in member.filename
                or "\\" in member.filename
                or member.flag_bits
                or member.compress_type != zipfile.ZIP_STORED
                or member.compress_size != member.file_size
                or not 0 < member.file_size <= MAX_MANIFEST_BYTES
            ):
                raise ManifestError("Invalid bundle member")
            contents[member.filename] = archive.read(member)
    # Reject ambiguous ZIP metadata, leading/trailing data and noncanonical file attributes.
    if _archive(contents) != data:
        raise ManifestError("Noncanonical bundle")
    return contents


def inspect_bundle(data: bytes) -> Inspected:
    try:
        files = _members(data)
        index = files.pop(_INDEX)
        signature = files.pop(_SIGNATURE, None)
        if not hmac.compare_digest(index, _index(files)):
            raise ManifestError("Bundle checksum mismatch")
        fingerprint = None
        if signature is not None:
            if len(signature) != 96:
                raise ManifestError("Invalid bundle signature")
            public = signature[:32]
            Ed25519PublicKey.from_public_bytes(public).verify(signature[32:], _DOMAIN + index)
            fingerprint = hashlib.sha256(public).hexdigest()
        manifest = parse_manifest(files[_MANIFEST])
        module = module_name(manifest)
        expected = {_MANIFEST, module}
        if len(manifest.contributes.panels) == 1:
            expected.add(_PANEL)
        if len(manifest.contributes.panels) > 1 or set(files) != expected:
            raise ManifestError("Unexpected package content")
        if render(manifest) != files[_MANIFEST] or from_source(manifest, files[module]) != manifest:
            raise ManifestError("Package declarations do not match the source")
        return Inspected(manifest, fingerprint, hashlib.sha256(data).hexdigest())
    except ManifestError:
        raise
    except (
        InvalidSignature,
        ValueError,
        KeyError,
        OSError,
        EOFError,
        struct.error,
        zipfile.BadZipFile,
        NotImplementedError,
    ):
        raise ManifestError("Invalid plugin bundle or signature") from None
