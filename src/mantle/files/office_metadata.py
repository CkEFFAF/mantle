"""Read and validate the current library snapshot for a WOPI callback."""

from dataclasses import dataclass
from typing import Literal

from mantle.files.service import Library
from mantle.substrate.library_protocol import Blob, Conflict, Invalid, Item, Missing, QuotaExceeded

from .office_access import Access
from .office_discovery import FORMATS

MAX_FILE = 32 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class OfficeFile:
    item: Item
    blob: Blob
    access: Access

    def info(self) -> dict[str, str | bool | int]:
        # Every callback is for the requesting user's private library.
        # WOPI requires alphanumeric, stable user ids and a string version.
        owner = self.access.user.hex
        return {
            "BaseFileName": self.item.name,
            "OwnerId": owner,
            "UserId": owner,
            "Size": self.blob.size,
            "Version": str(self.item.current_version_id),
            "UserCanWrite": self.access.write,
            "ReadOnly": not self.access.write,
            "UserCanNotWriteRelative": True,
            "SupportsUpdate": self.access.write,
            "SupportsLocks": self.access.write,
            "SupportsGetLock": self.access.write,
            "SupportsRename": False,
        }

    def check(self, current: Item) -> None:
        if current.id != self.item.id or current.deleted_at is not None:
            raise Missing
        if (
            current.version != self.item.version
            or current.current_version_id != self.item.current_version_id
        ):
            raise Conflict


async def snapshot(lib: Library, access: Access, action: Literal["read", "write"]) -> OfficeFile:
    if access.user != lib.user or (action == "write" and not access.write):
        raise Missing
    item, blob = await lib.content(access.file)
    prefix, _, ext = item.name.rpartition(".")
    if (
        item.kind != "file"
        or not prefix
        or ext.lower() not in FORMATS
        or item.provenance.get("ref") == f"document:{item.id}"
        or item.current_version_id is None
    ):
        raise Missing
    if blob.size and blob.media_type != "application/zip":
        raise Invalid
    if blob.size > MAX_FILE:
        raise QuotaExceeded
    return OfficeFile(item, blob, access)
