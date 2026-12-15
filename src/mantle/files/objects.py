"""Bounded staging and immutable object storage for the library."""

import asyncio
import hashlib
import os
import re
import shutil
import stat
from collections.abc import AsyncIterator
from dataclasses import dataclass
from io import BufferedReader
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import sleep
from typing import Any, Protocol
from uuid import UUID

from mantle.core.settings import Settings
from mantle.substrate.library_protocol import Invalid, StorageUnavailable, Upload

_CHUNK = 1024 * 1024
_VERIFY_DELAYS = (0.002, 0.008, 0.032) if os.name == "nt" else ()


def object_key(user: UUID, digest: str) -> str:
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise Invalid
    return f"blobs/{user}/{digest[:2]}/{digest}"


def sniff(head: bytes) -> str:
    for prefix, kind in (
        (b"\x89PNG\r\n\x1a\n", "image/png"),
        (b"\xff\xd8\xff", "image/jpeg"),
        (b"%PDF-", "application/pdf"),
        (b"GIF87a", "image/gif"),
        (b"GIF89a", "image/gif"),
        (b"PK\x03\x04", "application/zip"),
    ):
        if head.startswith(prefix):
            return kind
    if b"\0" in head:
        return "application/octet-stream"
    try:
        text = head.decode("utf-8-sig").lstrip().lower()
    except UnicodeDecodeError as error:
        if error.reason != "unexpected end of data":
            return "application/octet-stream"
        text = head[: error.start].decode("utf-8-sig").lstrip().lower()
    if "<svg" in text:
        return "image/svg+xml"
    if text.startswith(("<!doctype html", "<html", "<script", "<body", "<head")):
        return "text/html"
    return "text/plain"


@dataclass(frozen=True, slots=True)
class Prepared:
    path: Path
    sha256: str
    media_type: str
    size: int


class Staging:
    """Both backends use a private, shared staging volume for resumable uploads."""

    def __init__(self, root: Path) -> None:
        self.root = root / "library-parts"

    def _dir(self, user: UUID, key: UUID) -> Path:
        return self.root / str(user) / str(key)

    def part(self, user: UUID, key: UUID, n: int, data: bytes | tuple[bytes, ...]) -> None:
        folder = self._dir(user, key)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=folder, delete=False) as handle:
            path = Path(handle.name)
            try:
                handle.writelines((data,) if isinstance(data, bytes) else data)
                handle.flush()
                os.fsync(handle.fileno())
                handle.close()
                os.replace(path, folder / str(n))
            finally:
                handle.close()
                path.unlink(missing_ok=True)

    def assemble(self, user: UUID, upload: Upload) -> Prepared:
        folder = self._dir(user, upload.id)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        digest = hashlib.sha256()
        head = b""
        with NamedTemporaryFile(dir=folder, delete=False) as handle:
            path = Path(handle.name)
            try:
                buffer = memoryview(bytearray(min(upload.size, _CHUNK)))
                for n in range(1, upload.parts + 1):
                    part = hashlib.sha256()
                    with (folder / str(n)).open("rb") as source:
                        while count := source.readinto(buffer):
                            block = buffer[:count]
                            if not head:
                                head = bytes(block[:8192])
                            digest.update(block)
                            part.update(block)
                            handle.write(block)
                    if part.hexdigest() != upload.received[str(n)]:
                        raise Invalid
                sha = digest.hexdigest()
                if handle.tell() != upload.size or (
                    upload.expected_sha256 and upload.expected_sha256 != sha
                ):
                    raise Invalid
                handle.flush()
                os.fsync(handle.fileno())
                return Prepared(path, sha, sniff(head), upload.size)
            except BaseException:
                handle.close()
                path.unlink(missing_ok=True)
                raise

    def discard(self, user: UUID, key: UUID) -> None:
        try:
            shutil.rmtree(self._dir(user, key))
        except FileNotFoundError:
            pass


class BlobStore(Protocol):
    async def put(self, user: UUID, file: Prepared) -> None: ...
    async def open(self, user: UUID, sha: str, start: int, size: int) -> AsyncIterator[bytes]: ...
    async def delete(self, user: UUID, sha: str) -> None: ...


class Reader(Protocol):
    def read(self, size: int, /) -> bytes: ...
    def close(self) -> None: ...


async def _stream(reader: Reader, size: int) -> AsyncIterator[bytes]:
    try:
        left = size
        while left:
            chunk = await asyncio.to_thread(reader.read, min(_CHUNK, left))
            if not chunk or len(chunk) > left:
                raise StorageUnavailable
            left -= len(chunk)
            yield chunk
    finally:
        await asyncio.to_thread(reader.close)


def _open_winner(target: Path) -> BufferedReader:
    # On Windows the destination name can be visible just before the publishing
    # rename releases its handle. Retry only the read open, in the I/O thread.
    for delay in _VERIFY_DELAYS:
        try:
            return target.open("rb")
        except PermissionError:
            sleep(delay)
    return target.open("rb")


class LocalBlobs:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _put(self, user: UUID, file: Prepared) -> None:
        target = self.root / object_key(user, file.sha256)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            # On Windows rename publishes only if the key is absent. Replacing the
            # winner can fail with a sharing violation while another worker opens it.
            os.rename(file.path, target)
        except (FileExistsError, PermissionError):
            # Only reuse a regular file with the exact verified bytes.
            existing = target.lstat()
            if not stat.S_ISREG(existing.st_mode) or existing.st_size != file.size:
                raise
            with _open_winner(target) as handle:
                if (
                    not os.path.samestat(existing, os.fstat(handle.fileno()))
                    or hashlib.file_digest(handle, "sha256").hexdigest() != file.sha256
                ):
                    raise
        if os.name == "posix":
            descriptor = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)

    async def put(self, user: UUID, file: Prepared) -> None:
        await asyncio.to_thread(self._put, user, file)

    async def open(self, user: UUID, sha: str, start: int, size: int) -> AsyncIterator[bytes]:
        path = self.root / object_key(user, sha)

        def reader() -> Reader:
            handle = path.open("rb")
            try:
                if os.fstat(handle.fileno()).st_size < start + size:
                    raise StorageUnavailable
                handle.seek(start)
                return handle
            except BaseException:
                handle.close()
                raise

        return _stream(await asyncio.to_thread(reader), size)

    async def delete(self, user: UUID, sha: str) -> None:
        await asyncio.to_thread((self.root / object_key(user, sha)).unlink, missing_ok=True)


class S3Blobs:
    """Use an administrator-configured private bucket. Never return a bucket URL."""

    def __init__(self, client: Any, bucket: str) -> None:
        self.client = client
        self.bucket = bucket

    async def put(self, user: UUID, file: Prepared) -> None:
        try:
            await asyncio.to_thread(
                self.client.upload_file,
                str(file.path),
                self.bucket,
                object_key(user, file.sha256),
                ExtraArgs={"ContentType": file.media_type, "ContentDisposition": "attachment"},
            )
        except Exception:
            raise StorageUnavailable from None

    async def open(self, user: UUID, sha: str, start: int, size: int) -> AsyncIterator[bytes]:
        key = object_key(user, sha)
        request = {"Bucket": self.bucket, "Key": key}
        if size:
            request["Range"] = f"bytes={start}-{start + size - 1}"
        try:
            result = await asyncio.to_thread(self.client.get_object, **request)
            if result["ContentLength"] != size or (
                size
                and not result.get("ContentRange", "").startswith(
                    f"bytes {start}-{start + size - 1}/"
                )
            ):
                result["Body"].close()
                raise StorageUnavailable
            return _stream(result["Body"], size)
        except Exception:
            raise StorageUnavailable from None

    async def delete(self, user: UUID, sha: str) -> None:
        try:
            await asyncio.to_thread(
                self.client.delete_object, Bucket=self.bucket, Key=object_key(user, sha)
            )
        except Exception:
            raise StorageUnavailable from None


def backend(settings: Settings) -> BlobStore:
    if settings.s3_endpoint is None:
        return LocalBlobs(settings.storage_path)
    import boto3  # type: ignore[import-untyped]
    from botocore.config import Config  # type: ignore[import-untyped]

    assert settings.s3_access_key and settings.s3_secret_key and settings.s3_bucket
    client = boto3.session.Session().client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        region_name=settings.s3_region,
        aws_access_key_id=settings.s3_access_key.get_secret_value(),
        aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            retries={"max_attempts": 3},
            connect_timeout=5,
            read_timeout=60,
            proxies={},
        ),
    )
    return S3Blobs(client, settings.s3_bucket)
