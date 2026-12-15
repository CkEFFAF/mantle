"""Offline validation of the public, declarative part of a v2 plugin manifest.

Parsing never imports an entry point, contacts a server or creates an installation.
"""

import keyword
import os
import re
import stat
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from mantle.core.permissions import ActionClass

MAX_MANIFEST_BYTES = 256 * 1024
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_DOMAIN = re.compile(rf"(?:{_LABEL}\.)+[a-z](?:[a-z0-9-]{{0,61}}[a-z0-9])?")
_ID = re.compile(rf"[a-z](?:[a-z0-9-]{{0,61}}[a-z0-9])?(?:\.{_LABEL})+")
_IDENTIFIER = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]*")
_NUM = r"(?:0|[1-9][0-9]*)"
_PRE = rf"(?:{_NUM}|[0-9]*[a-zA-Z-][a-zA-Z0-9-]*)"
_SEMVER = re.compile(
    rf"{_NUM}\.{_NUM}\.{_NUM}(?:-{_PRE}(?:\.{_PRE})*)?(?:\+[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*)?"
)
Name = Annotated[
    str, StringConstraints(max_length=100, pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")
]
RecordName = Annotated[Name, StringConstraints(max_length=64)]
Host = Annotated[str, StringConstraints(min_length=3, max_length=253)]
Kinds = Annotated[tuple[Name, ...], Field(max_length=128)]
PERMISSION_KINDS = ("records", "tools", "network", "events")


class ManifestError(ValueError):
    """Safe to report without including the input document."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _host(name: str) -> bool:
    return bool(_DOMAIN.fullmatch(name)) and not name.endswith(".localhost")


class RequestedPermissions(_Model):
    """A report includes both explicit and implicit record rights."""

    records: tuple[RecordName, ...] = Field(default=(), max_length=256)
    tools: Kinds = ()
    network: tuple[Host, ...] = Field(default=(), max_length=128)
    events: Kinds = ()

    @model_validator(mode="after")
    def validate_permissions(self) -> Self:
        for items in (self.records, self.tools, self.network, self.events):
            if len(set(items)) != len(items):
                raise ValueError("Duplicate permission")
        if not all(_host(host) for host in self.network):
            raise ValueError("Expected an exact lowercase DNS name")
        return self

    def difference(self, other: Self) -> dict[str, list[str]]:
        return {
            kind: sorted(set(getattr(self, kind)) - set(getattr(other, kind)))
            for kind in PERMISSION_KINDS
        }


class Permissions(RequestedPermissions):
    records: tuple[RecordName, ...] = Field(default=(), max_length=128)


class Runtime(_Model):
    kind: Literal["python", "http"]
    entry: str = Field(min_length=1, max_length=512)

    @model_validator(mode="after")
    def validate_entry(self) -> Self:
        if self.kind == "python":
            module, separator, symbol = self.entry.partition(":")
            parts = [*module.split("."), symbol]
            if not separator or any(
                not _IDENTIFIER.fullmatch(p) or keyword.iskeyword(p) for p in parts
            ):
                raise ValueError("Expected module:object")
        else:
            if not self.entry.isascii() or any(
                ord(c) <= 32 or ord(c) == 127 or c in "\\?#" for c in self.entry
            ):
                raise ValueError("Invalid endpoint")
            parts_url = urlsplit(self.entry)
            if (
                not self.entry.startswith("https://")
                or parts_url.scheme != "https"
                or not _host(parts_url.netloc)
                or parts_url.hostname != parts_url.netloc
            ):
                raise ValueError("Expected an HTTPS endpoint without credentials")
        return self


class Contribution(_Model):
    name: Name


class Record(Contribution):
    name: RecordName
    version: int = Field(strict=True, ge=1, le=2**31 - 1)


class Tool(Contribution):
    action_class: ActionClass


class Contributions(_Model):
    record_schemas: tuple[Record, ...] = Field(default=(), max_length=128)
    tools: tuple[Tool, ...] = Field(default=(), max_length=128)
    panels: tuple[Contribution, ...] = Field(default=(), max_length=128)
    triggers: tuple[Contribution, ...] = Field(default=(), max_length=128)
    channels: tuple[Contribution, ...] = Field(default=(), max_length=128)
    importers: tuple[Contribution, ...] = Field(default=(), max_length=128)

    @model_validator(mode="after")
    def unique(self) -> Self:
        for group in (
            self.record_schemas,
            self.tools,
            self.panels,
            self.triggers,
            self.channels,
            self.importers,
        ):
            if len({entry.name for entry in group}) != len(group):
                raise ValueError("Duplicate contribution")
        return self


class Manifest(_Model):
    id: str = Field(min_length=3, max_length=253)
    version: str = Field(max_length=100)
    mantle: str = Field(min_length=1, max_length=256)
    runtime: Runtime
    permissions: Permissions = Permissions()
    contributes: Contributions = Contributions()

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        if not _ID.fullmatch(self.id) or not _SEMVER.fullmatch(self.version):
            raise ValueError("Invalid plugin identity")
        if not self.mantle.strip() or not all(part.strip() for part in self.mantle.split(",")):
            raise ValueError("Empty version range")
        spec = SpecifierSet(self.mantle)
        if not spec or any(condition.operator == "===" for condition in spec):
            raise ValueError("Invalid compatibility range")
        if (
            self.runtime.kind == "http"
            and urlsplit(self.runtime.entry).hostname not in self.permissions.network
        ):
            raise ValueError("HTTP entry must appear in the declared domains")
        return self

    def compatible(self, server_version: str) -> bool:
        if len(server_version) > 256 or server_version.strip() != server_version:
            raise ManifestError("Invalid Mantle server version")
        try:
            return SpecifierSet(self.mantle).contains(Version(server_version), prereleases=True)
        except (InvalidVersion, ValueError):
            raise ManifestError("Invalid Mantle server version") from None

    def requested(self) -> RequestedPermissions:
        kinds = set(self.permissions.records) | {
            schema.name for schema in self.contributes.record_schemas
        }
        return RequestedPermissions(
            records=tuple(sorted(kinds)),
            tools=self.permissions.tools,
            network=self.permissions.network,
            events=self.permissions.events,
        )


def parse_manifest(data: bytes) -> Manifest:
    if len(data) > MAX_MANIFEST_BYTES:
        raise ManifestError("Manifest exceeds 256 KiB")
    try:
        parsed = tomllib.loads(data.decode("utf-8"))
        return Manifest.model_validate(parsed)
    except ValidationError as exc:
        location = exc.errors(include_input=False, include_context=False, include_url=False)[0][
            "loc"
        ]
        section = location[0] if location and location[0] in Manifest.model_fields else "manifest"
        raise ManifestError(f"Invalid plugin declaration in {section}") from None
    except (ValueError, InvalidSpecifier, OverflowError, RecursionError):
        raise ManifestError("Invalid UTF-8 TOML or version range") from None


def read_regular(path: Path, limit: int) -> bytes:
    # A path can be replaced between lstat and open. Match the opened handle before reading.
    flags = (
        os.O_RDONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        expected = path.lstat()
        if not stat.S_ISREG(expected.st_mode):
            raise ManifestError("Expected a regular plugin file")
        with os.fdopen(os.open(path, flags), "rb") as handle:
            opened = os.fstat(handle.fileno())
            if (
                not stat.S_ISREG(opened.st_mode)
                or not os.path.samestat(expected, opened)
                or not os.path.samestat(path.lstat(), opened)
            ):
                raise ManifestError("Plugin file changed while opening")
            payload = handle.read(limit + 1)
            if len(payload) > limit:
                raise ManifestError("Plugin input exceeds size limit")
            return payload
    except OSError:
        raise ManifestError("Could not read the plugin file") from None


def read_manifest(path: Path) -> Manifest:
    return parse_manifest(read_regular(path, MAX_MANIFEST_BYTES))


@dataclass(frozen=True)
class Review:
    added: dict[str, list[str]]
    removed: dict[str, list[str]]
    changed_schemas: list[str]
    changed_tools: list[str]
    runtime_changed: bool


def compare(current: Manifest, previous: Manifest | None) -> Review:
    """Show declaration differences. Never infer a user's grants from a manifest."""
    if previous and current.id != previous.id:
        raise ManifestError("Cannot compare different plugin identities")
    before = previous.requested() if previous else RequestedPermissions()
    after = current.requested()
    old = previous.contributes if previous else Contributions()
    schemas = {s.name: s.version for s in old.record_schemas}
    tools = {t.name: t.action_class for t in old.tools}
    versions = {s.name: s.version for s in current.contributes.record_schemas}
    actions = {t.name: t.action_class for t in current.contributes.tools}
    return Review(
        after.difference(before),
        before.difference(after),
        sorted(k for k in schemas.keys() | versions.keys() if schemas.get(k) != versions.get(k)),
        sorted(k for k in tools.keys() | actions.keys() if tools.get(k) != actions.get(k)),
        bool(previous and current.runtime != previous.runtime),
    )
