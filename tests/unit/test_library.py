"""Byte ranges, file policy, local storage and optional loopback MinIO contract."""

import asyncio
import os
import secrets
from hashlib import sha256
from pathlib import Path
from uuid import UUID

import pytest
from fastapi import Request
from pydantic import SecretStr, ValidationError

from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.files.objects import LocalBlobs, Prepared, S3Blobs, Staging, backend, object_key, sniff
from mantle.files.service import Library, byte_range, filename, link_url
from mantle.gateway.routes.library import put_part
from mantle.substrate.library_fakes import FakeLibraryStore
from mantle.substrate.library_protocol import PART_SIZE, Conflict, Invalid, StorageUnavailable


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, (0, 10)),
        ("bytes=3-", (3, 7)),
        ("bytes=-2", (8, 2)),
        ("bytes=0-19", (0, 10)),
        ("bytes=0-0", (0, 1)),
        ("bytes=-99", (0, 10)),
    ],
)
def test_single_range(value, expected):
    assert byte_range(value, 10) == expected
    assert byte_range(None, 0) == (0, 0)


@pytest.mark.parametrize(
    "bad",
    [
        "bytes=-",
        "bytes=-0",
        "bytes=7-5",
        "bytes=10-",
        "bytes=1-4,5-9",
        "pages=1-3",
        "bytes=+5-6",
        "bytes=00-3\n",
    ],
)
def test_range_rejects_overflow_and_empty(bad):
    with pytest.raises(Invalid):
        byte_range(bad, 10)
    with pytest.raises(Invalid):
        byte_range("bytes=0-", 0)


@pytest.mark.parametrize(
    "bad", ["", ".", "..", "a/b", "a\\b", "a\0b", "a\r\nb", "x\u202ey", "日" * 86, " title"]
)
def test_normalized_single_segment(bad):
    assert filename("e\u0301.txt") == "é.txt"
    with pytest.raises(Invalid):
        filename(bad)


@pytest.mark.parametrize(
    "bad",
    [
        "file:///etc",
        "https://user@host/",
        "javascript:run()",
        "//host/path",
        "https://x/\ry",
        "https://[::1",
    ],
)
def test_links_have_no_local_or_script_scheme(bad):
    assert link_url("https://example.test/1") == "https://example.test/1"
    with pytest.raises(Invalid):
        link_url(bad)


def test_media_and_storage_configuration_fail_closed():
    assert sniff(b"%PDF-1.3") == "application/pdf"
    assert sniff(b"\xef\xbb\xbf   <!DOCTYPE html>") == "text/html"
    assert sniff(b"<?xml?><svg/>") == "image/svg+xml"
    assert sniff(b"\0") == "application/octet-stream"
    with pytest.raises(ValidationError):
        Settings(s3_bucket="alone")
    with pytest.raises(ValidationError):
        Settings(
            s3_endpoint="http://storage.example.test",
            s3_bucket="objects",
            s3_access_key=SecretStr("local"),
            s3_secret_key=SecretStr("test"),
        )


async def test_put_keeps_order_and_digest_for_small_fragments(tmp_path: Path):
    clock = FakeClock()
    ctx = TenantContext(UUID(int=1))
    lib = Library(
        FakeLibraryStore(),
        LocalBlobs(tmp_path),
        Staging(tmp_path),
        ctx,
        clock,
        UUID7Source(clock),
        1024,
    )
    content = bytes(range(256)) * 3
    digest = sha256(content).hexdigest()
    upload = await lib.begin(f"user:{ctx.user_id}", "data.bin", len(content))
    pieces = iter(content)

    async def receive():
        piece = next(pieces, None)
        return {
            "type": "http.request",
            "body": bytes([piece]) if piece is not None else b"",
            "more_body": piece is not None,
        }

    result = await put_part(Request({"type": "http"}, receive), upload, lib, 1, digest)
    assert result.sha256 == digest
    verified = await lib.prepare(upload.id)
    assert verified == digest


async def test_failed_put_cannot_publish_and_tampered_part_is_detected(tmp_path: Path):
    class Broken(LocalBlobs):
        async def put(self, user: UUID, file: Prepared) -> None:
            raise StorageUnavailable

    clock = FakeClock()
    ctx = TenantContext(UUID(int=1))
    lib = Library(
        FakeLibraryStore(),
        Broken(tmp_path),
        Staging(tmp_path),
        ctx,
        clock,
        UUID7Source(clock),
        1024,
    )
    upload = await lib.begin(f"user:{ctx.user_id}", "note", 4)
    await lib.part(upload.id, 1, b"text")
    with pytest.raises(StorageUnavailable):
        await lib.prepare(upload.id)
    with pytest.raises(Conflict):
        await lib.publish(upload.id, sha256(b"text").hexdigest())
    assert await lib.list_items(upload.scope_id) == []
    lib.staging.part(ctx.user_id, upload.id, 1, b"fake")
    with pytest.raises(Invalid):
        await lib.prepare(upload.id)


@pytest.mark.parametrize(
    "kind", ["local"] + (["s3"] if os.getenv("MANTLE_TEST_MINIO_PORT") else [])
)
async def test_blob_backend_contract(kind: str, tmp_path: Path):
    """A disposable bucket on loopback only. CI runs both implementations."""
    config = Settings(storage_path=tmp_path)
    if kind == "s3":
        config = Settings(
            storage_path=tmp_path,
            s3_endpoint=f"http://127.0.0.1:{int(os.environ['MANTLE_TEST_MINIO_PORT'])}",
            s3_access_key=SecretStr(os.environ["MINIO_ROOT_USER"]),
            s3_secret_key=SecretStr(os.environ["MINIO_ROOT_PASSWORD"]),
            s3_bucket="mantle-test-" + secrets.token_hex(8),
        )
    store = backend(config)
    if isinstance(store, S3Blobs):
        store.client.create_bucket(Bucket=store.bucket)
    owners = [UUID(int=1), UUID(int=2)]
    try:
        for data in (b"", b"hello", b"m" * (PART_SIZE + 42)):
            digest = sha256(data).hexdigest()
            for user in owners:
                file = tmp_path / "object"
                file.write_bytes(data)
                await store.put(user, Prepared(file, digest, "text/plain", len(data)))
                stream = await store.open(user, digest, 0, len(data))
                assert b"".join([piece async for piece in stream]) == data
            await store.delete(owners[0], digest)
            with pytest.raises((StorageUnavailable, FileNotFoundError)):
                await store.open(owners[0], digest, 0, len(data))
            if data:
                stream = await store.open(owners[1], digest, len(data) - 3, 3)
                assert b"".join([piece async for piece in stream]) == data[-3:]
            await store.delete(owners[1], digest)
    finally:
        if isinstance(store, S3Blobs):
            for row in store.client.list_objects_v2(Bucket=store.bucket).get("Contents", []):
                store.client.delete_object(Bucket=store.bucket, Key=row["Key"])
            store.client.delete_bucket(Bucket=store.bucket)


@pytest.mark.parametrize("refusal", [FileExistsError, PermissionError])
@pytest.mark.parametrize("winner", [b"same", b"diff", b"longer", None])
async def test_local_publish_recovers_only_a_verified_concurrent_winner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, winner: bytes | None, refusal: type[OSError]
):
    store = LocalBlobs(tmp_path)
    user = UUID(int=1)
    data = b"same"
    digest = sha256(data).hexdigest()
    target = tmp_path / object_key(user, digest)
    staged = tmp_path / "pending"
    staged.write_bytes(data)
    prepared = Prepared(staged, digest, "text/plain", len(data))

    def race(source: Path, destination: Path) -> None:
        assert source == staged and destination == target
        if winner is not None:
            target.write_bytes(winner)
        raise refusal("Concurrent publication denied")

    monkeypatch.setattr(os, "rename", race)
    if winner == data:
        await store.put(user, prepared)
    else:
        with pytest.raises(OSError):
            await store.put(user, prepared)
    if winner is not None:
        assert target.read_bytes() == winner
    else:
        assert not target.exists()


async def test_simultaneous_local_publication_preserves_open_reader(tmp_path: Path):
    store = LocalBlobs(tmp_path)
    user = UUID(int=1)
    data = b"immutable object"
    digest = sha256(data).hexdigest()

    async def publish(n: int) -> None:
        staged = tmp_path / f"upload-{n}"
        staged.write_bytes(data)
        try:
            await store.put(user, Prepared(staged, digest, "text/plain", len(data)))
        finally:
            staged.unlink(missing_ok=True)

    await asyncio.gather(*(publish(n) for n in range(8)))
    target = tmp_path / object_key(user, digest)
    with target.open("rb") as reader:
        await publish(8)
        assert reader.read() == data
    assert target.read_bytes() == data


@pytest.mark.parametrize(
    ("refusals", "winner", "expected_attempts", "succeeds"),
    [(2, b"same", 3, True), (2, b"diff", 3, False), (9, b"same", 4, False)],
)
async def test_windows_concurrent_publish_only_retries_open_and_verifies_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    refusals: int,
    winner: bytes,
    expected_attempts: int,
    succeeds: bool,
):
    from mantle.files import objects

    data = b"same"
    store = LocalBlobs(tmp_path)
    user = UUID(int=1)
    staged = tmp_path / "pending"
    staged.write_bytes(data)
    prepared = Prepared(staged, sha256(data).hexdigest(), "text/plain", len(data))
    target = tmp_path / object_key(user, prepared.sha256)
    target.parent.mkdir(parents=True)
    target.write_bytes(winner)
    moves = attempts = 0
    waits = []
    original = Path.open

    def publish(path, destination):
        nonlocal moves
        assert path == staged and destination == target
        moves += 1
        raise FileExistsError

    def sharing_violation(path, *args, **kwargs):
        nonlocal attempts
        if path == target:
            assert args == ("rb",)
            attempts += 1
            if attempts <= refusals:
                raise PermissionError
        return original(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(objects, "_VERIFY_DELAYS", (0.002, 0.008, 0.032))
        patch.setattr(objects, "sleep", waits.append)
        patch.setattr(os, "rename", publish)
        patch.setattr(Path, "open", sharing_violation)
        if succeeds:
            await store.put(user, prepared)
        else:
            with pytest.raises(PermissionError if refusals > 3 else FileExistsError):
                await store.put(user, prepared)
    assert moves == 1 and attempts == expected_attempts
    assert waits == [0.002, 0.008, 0.032][: attempts - 1]
    assert target.read_bytes() == winner and staged.read_bytes() == data
