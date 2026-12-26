"""M4 device file service on a real temporary filesystem."""

import asyncio
import base64
import hashlib
import os
import time
from pathlib import Path

import pytest
from mantle_device.files import CHUNK, MAX_TEXT, OperationError, set_allowed, set_excluded
from mantle_device.operations import Operations


@pytest.fixture
def tree(tmp_path):
    config = tmp_path / "config"
    root = tmp_path / "work"
    config.mkdir()
    root.mkdir()
    set_allowed(config, [root])
    return Operations(config), root


async def quiet(level, message):
    pass


async def test_ordered_pages_and_bounds(tree):
    ops, root = tree
    assert "files.v2" in ops.features()
    for i in range(1003):
        (root / f"{i:04}.txt").touch()
    args = {"path": str(root)}
    start = time.perf_counter()
    page = await ops.run("files.list", args, quiet)
    elapsed = (time.perf_counter() - start) * 1000
    print(f"device list 1000 = {elapsed:.1f} ms")
    assert len(page["entries"]) == 1000
    assert page["truncated"] and page["next_cursor"] == "0999.txt"
    (root / "0001.txt").unlink()
    tail = await ops.run("files.list", args | {"cursor": page["next_cursor"]}, quiet)
    assert [r["name"] for r in tail["entries"]] == ["1000.txt", "1001.txt", "1002.txt"]
    assert not tail["truncated"] and tail["next_cursor"] is None
    for bad in [{"limit": 0}, {"limit": True}, {"limit": 1001}, {"cursor": "dir/file"}]:
        with pytest.raises(OperationError):
            await ops.run("files.list", args | bad, quiet)


async def test_range_and_hash(tree):
    ops, root = tree
    file = root / "notes"
    data = b"abc" * 2_000_000
    file.write_bytes(data)
    args = {"path": str(file)}
    meta = await ops.run("files.stat", args, quiet)
    assert meta["content_hash"] is None and meta["size"] == len(data)
    hashed = await ops.run("files.stat", args | {"hash": True}, quiet)
    assert hashed["content_hash"] == hashlib.sha256(data).hexdigest()
    read = await ops.run("files.read", args | {"offset": 4 * 1024 * 1024, "length": CHUNK}, quiet)
    assert base64.b64decode(read["data"]) == data[4194304 : 4194304 + CHUNK]
    assert not read["eof"]
    for bad in [{"offset": -1}, {"offset": len(data) + 1}, {"length": CHUNK + 1}, {"offset": True}]:
        with pytest.raises(OperationError):
            await ops.run("files.read", args | bad, quiet)
    file.write_bytes(b"new")
    with pytest.raises(OperationError) as conflict:
        await ops.run("files.read", args | {"version": read["version"]}, quiet)
    assert conflict.value.code == "version_conflict"


async def test_search_exclusions_and_binary(tree):
    ops, root = tree
    hidden = root / "hidden"
    hidden.mkdir()
    private = hidden / "private.txt"
    private.write_bytes(b"Result 42")
    set_excluded(ops.directory, [hidden])
    staged = root / ".MANTLE-STAGED-shadow.txt"
    staged.write_bytes(b"Result 42")
    with pytest.raises(OperationError):
        await ops.run("files.read", {"path": str(staged)}, quiet)
    sub = root / "sub"
    sub.mkdir()
    target = sub / "match.txt"
    target.write_bytes("结果 Result 42".encode())
    (root / "binary").write_bytes(b"Result 42\0")
    (root / "invalid").write_bytes(b"Result 42\xff")
    with (root / "large").open("wb") as out:
        out.write(b"Result 42")
        out.truncate(MAX_TEXT + 1)
    listing = await ops.run("files.list", {"path": str(root)}, quiet)
    assert "hidden" not in [r["name"] for r in listing["entries"]]
    for op in ["files.stat", "files.read", "files.write", "files.list"]:
        with pytest.raises(OperationError) as denied:
            await ops.run(op, {"path": str(private)}, quiet)
        assert denied.value.code == "forbidden"
    for query, mode in (("*.txt", "name"), (r"Result \d+", "content")):
        result = await ops.run(
            "files.search", {"root": str(root), "query": query, "mode": mode}, quiet
        )
        assert [r["path"] for r in result["matches"]] == [str(target)]
        assert "Result" not in str(result)
    for pattern in ["[", "(foo)\\1"]:
        with pytest.raises(OperationError) as invalid:
            await ops.run(
                "files.search", {"root": str(root), "query": pattern, "mode": "content"}, quiet
            )
        assert invalid.value.code == "validation_failed"
    (ops.directory / "excluded.json").write_bytes(b"bad")
    with pytest.raises(OperationError):
        await ops.run("files.stat", {"path": str(private)}, quiet)


async def test_no_traversal_links_or_narrower_grant_escape(tree, tmp_path):
    ops, root = tree
    sub = root / "sub"
    sub.mkdir()
    secret = root / "secret"
    secret.write_bytes(b"content")
    link = sub / "link"
    link.symlink_to(root, target_is_directory=True)
    for raw in (str(sub / ".." / "secret"), str(link / "secret"), str(tmp_path / "outside")):
        with pytest.raises(OperationError) as denied:
            await ops.run("files.read", {"path": raw}, quiet)
        assert denied.value.code == "forbidden"
    for op, key in [
        ("files.list", "path"),
        ("files.search", "root"),
        ("files.stat", "path"),
        ("files.write", "path"),
    ]:
        with pytest.raises(OperationError) as denied:
            await ops.run(op, {key: str(root), "query": "*", "allowed_root": str(sub)}, quiet)
        assert denied.value.code == "forbidden"
    result = await ops.run("files.search", {"root": str(sub), "query": "*"}, quiet)
    assert result["matches"] == []


async def test_a_boundary_above_the_allowed_folder_writes_one_new_path(tree, tmp_path):
    """What the server sends for a write approved once: the top of the filesystem."""
    ops, root = tree
    path = root / "new" / "deep" / "note.md"
    data = {"data": base64.b64encode(b"copied").decode(), "base_hash": None}
    for bad, boundary in ((path, path), (tmp_path / "outside.md", tmp_path.anchor)):
        with pytest.raises(OperationError) as refused:
            await ops.run(
                "files.write", {"path": str(bad), "allowed_root": str(boundary), **data}, quiet
            )
        assert refused.value.code == "forbidden"
    args = {"path": str(path), "allowed_root": path.anchor, "parents": True, **data}
    await ops.run("files.write", args, quiet)
    assert path.read_bytes() == b"copied"


async def test_save_preserves_stale_edits_and_only_one_winner(tree):
    ops, root = tree
    path = root / "note.md"
    path.write_bytes(b"before")
    if os.name == "posix":
        path.chmod(0o640)
    args = {"path": str(path), "base_hash": hashlib.sha256(b"before").hexdigest()}
    results = await asyncio.gather(
        *(
            ops.run("files.write", args | {"data": base64.b64encode(value).decode()}, quiet)
            for value in (b"first", b"second")
        ),
        return_exceptions=True,
    )
    assert [v.code for v in results if isinstance(v, OperationError)] == ["version_conflict"]
    winner = next(v for v in results if isinstance(v, dict))
    assert path.read_bytes() in (b"first", b"second")
    assert winner["content_hash"] == hashlib.sha256(path.read_bytes()).hexdigest()
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o640
    assert list(root.iterdir()) == [path]


async def test_staged_save_rechecks_original_and_discards_on_abort(tree):
    ops, root = tree
    path = root / "note.md"
    path.write_bytes(b"before")
    args = {
        "path": str(path),
        "base_hash": hashlib.sha256(b"before").hexdigest(),
        "transfer_id": "11111111-1111-1111-1111-111111111111",
    }
    await ops.run("files.write", args | {"mode": "stage", "offset": 0, "data": "eA=="}, quiet)
    assert path.read_bytes() == b"before"
    path.write_bytes(b"edited elsewhere")
    with pytest.raises(OperationError) as conflict:
        await ops.run("files.write", args | {"mode": "commit", "offset": 1}, quiet)
    assert conflict.value.code == "version_conflict"
    await ops.run("files.write", args | {"mode": "abort"}, quiet)
    assert path.read_bytes() == b"edited elsewhere"
    assert list(root.iterdir()) == [path]


async def test_staged_copies_report_progress_and_must_match_their_source(tree):
    ops, root = tree
    path = root / "copy.bin"
    args = {"path": str(path), "transfer_id": "22222222-2222-2222-2222-222222222222"}
    assert await ops.run("files.write", args | {"mode": "status"}, quiet) == {
        "path": str(path),
        "offset": 0,
        "source": None,
    }
    first = base64.b64encode(b"hello ").decode()
    await ops.run(
        "files.write",
        args | {"mode": "stage", "offset": 0, "data": first, "source_version": "v1"},
        quiet,
    )
    # A resumed copy learns how far it got and which source version that was.
    status = await ops.run("files.write", args | {"mode": "status"}, quiet)
    assert (status["offset"], status["source"]) == (6, "v1")
    rest = base64.b64encode(b"world").decode()
    await ops.run("files.write", args | {"mode": "stage", "offset": 6, "data": rest}, quiet)
    with pytest.raises(OperationError) as invalid:
        await ops.run("files.write", args | {"mode": "stage", "offset": 11, "sha256": "x"}, quiet)
    assert invalid.value.code == "validation_failed"
    wrong = hashlib.sha256(b"something else").hexdigest()
    with pytest.raises(OperationError) as corrupt:
        await ops.run(
            "files.write", args | {"mode": "commit", "offset": 11, "sha256": wrong}, quiet
        )
    assert (corrupt.value.code, str(corrupt.value)) == (
        "state_conflict",
        "The copy does not match the source",
    )
    # Corrupt bytes are discarded: nothing is left to resume and nothing was written.
    assert (await ops.run("files.write", args | {"mode": "status"}, quiet))["offset"] == 0
    assert list(root.iterdir()) == []

    await ops.run("files.write", args | {"mode": "stage", "offset": 0, "data": first}, quiet)
    await ops.run("files.write", args | {"mode": "stage", "offset": 6, "data": rest}, quiet)
    right = hashlib.sha256(b"hello world").hexdigest()
    done = await ops.run(
        "files.write", args | {"mode": "commit", "offset": 11, "sha256": right}, quiet
    )
    assert done["content_hash"] == right and path.read_bytes() == b"hello world"


async def test_transfer_chunk_digest_is_checked_before_a_staged_write(tree):
    ops, root = tree
    assert "transfer.v1" in ops.features()
    target = root / "copy.bin"
    key = {"path": str(target), "transfer_id": "33333333-3333-3333-3333-333333333333"}
    payload = {"mode": "stage", "offset": 0, "data": base64.b64encode(b"content").decode()}
    with pytest.raises(OperationError, match="failed verification"):
        await ops.run("files.write", key | payload | {"chunk_sha256": "f" * 64}, quiet)
    status = await ops.run("files.write", key | {"mode": "status"}, quiet)
    assert status["offset"] == 0 and not target.exists()
    digest = hashlib.sha256(b"content").hexdigest()
    answer = await ops.run("files.write", key | payload | {"chunk_sha256": digest}, quiet)
    assert answer["chunk_sha256"] == digest and not target.exists()
    ops.close_transfers(reconnect=True)
    held = await ops.run("files.write", key | {"mode": "status"}, quiet)
    assert held["offset"] == 7 and held["chunk_sha256"] == digest
    await ops.run("files.write", key | {"mode": "commit", "offset": 7, "sha256": digest}, quiet)
    assert target.read_bytes() == b"content"


@pytest.mark.skipif(os.name == "nt", reason="Links need a privilege on Windows")
async def test_links_show_where_they_lead_only_inside_the_allowed_folders(tree, tmp_path):
    ops, root = tree
    (root / "data").mkdir()
    (root / "data" / "log.txt").write_text("hi")
    outside = tmp_path / "outside"
    outside.mkdir()
    for name, target in [("latest", root / "data"), ("log", root / "data" / "log.txt")]:
        (root / name).symlink_to(target)
    (root / "away").symlink_to(outside)
    (root / "gone").symlink_to(root / "missing")
    (root / "loop").symlink_to(root / "loop")
    plain = await ops.run("files.list", {"path": str(root)}, quiet)
    assert [row["name"] for row in plain["entries"]] == ["data"]
    page = await ops.run("files.list", {"path": str(root), "links": True}, quiet)
    assert [(r["name"], r["kind"], r.get("target")) for r in page["entries"]] == [
        ("data", "dir", None),
        ("latest", "dir", str(root / "data")),
        ("log", "file", str(root / "data" / "log.txt")),
    ]
    with pytest.raises(OperationError):
        await ops.run("files.list", {"path": str(root / "latest")}, quiet)
    shared = {"path": str(root), "links": True, "allowed_root": str(root)}
    assert len((await ops.run("files.list", shared, quiet))["entries"]) == 3


@pytest.mark.skipif(os.name == "nt", reason="POSIX root")
async def test_the_whole_disk_can_be_listed_from_its_root(tmp_path):
    ops = Operations(tmp_path)
    page = await ops.run("files.list", {"path": "/", "links": True}, quiet)
    assert {"etc", "tmp"} <= {row["name"] for row in page["entries"]}
    with pytest.raises(OperationError):
        await ops.run("files.stat", {"path": "/"}, quiet)


async def test_a_file_is_deleted_only_while_it_has_the_expected_content(tree, tmp_path):
    ops, root = tree
    assert "files.delete.v1" in ops.features()
    file = root / "copy.pdf"
    file.write_bytes(b"kept")
    digest = hashlib.sha256(b"kept").hexdigest()
    args = {"path": str(file), "sha256": digest}
    for bad in ({"sha256": None}, {"sha256": "short"}, {"path": str(root)}):
        with pytest.raises(OperationError):
            await ops.run("files.delete", args | bad, quiet)
    file.write_bytes(b"edited by its owner")
    with pytest.raises(OperationError) as changed:
        await ops.run("files.delete", args, quiet)
    assert changed.value.code == "version_conflict" and file.exists()
    file.write_bytes(b"kept")
    assert (await ops.run("files.delete", args, quiet))["deleted"] is True
    assert not file.exists() and root.is_dir()
    with pytest.raises(OperationError) as gone:
        await ops.run("files.delete", args, quiet)
    assert gone.value.code == "not_found"
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(b"kept")
    with pytest.raises(OperationError):
        await ops.run("files.delete", args | {"path": str(outside)}, quiet)
    assert outside.exists()


async def test_a_folder_is_made_only_inside_what_is_allowed(tree, tmp_path):
    ops, root = tree
    assert "files.mkdir.v1" in ops.features()
    new = root / "资料"
    assert await ops.run("files.mkdir", {"path": str(new)}, quiet) == {"path": str(new)}
    assert new.is_dir() and not list(new.iterdir())
    (new / "kept").touch()

    async def refused(path, **more):
        with pytest.raises(OperationError) as error:
            await ops.run("files.mkdir", {"path": str(path)} | more, quiet)
        return error.value.code

    assert await refused(new) == "already_exists" and (new / "kept").exists()
    assert await refused(root / "none" / "below") == "not_found"
    assert await refused(tmp_path / "outside") == "forbidden"
    assert await refused(root / "beside", allowed_root=str(new)) == "forbidden"
    assert await refused(root) == "forbidden"
    hidden = root / "hidden"
    set_excluded(tmp_path / "config", [hidden])
    assert await refused(hidden) == "forbidden"
    assert not (tmp_path / "outside").exists() and not (root / "beside").exists()


@pytest.mark.skipif(os.name == "nt", reason="needs symbolic links")
async def test_a_folder_is_not_made_through_a_link(tree, tmp_path):
    ops, root = tree
    (tmp_path / "elsewhere").mkdir()
    (root / "link").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(OperationError):
        await ops.run("files.mkdir", {"path": str(root / "link" / "new")}, quiet)
    assert not list((tmp_path / "elsewhere").iterdir())


async def test_a_new_device_opens_its_real_home_drives_and_the_folders_between(tmp_path):
    """What the file panel does first, on the machine the tests run on."""
    ops = Operations(tmp_path / "config")
    info = await ops.run("system.info", {}, quiet)
    home = info["home"]
    assert info["allowed"]
    assert any(Path(home).is_relative_to(root) for root in info["allowed"])
    for path in [*info["allowed"], home, *map(str, Path(home).parents)]:
        page = await ops.run("files.list", {"path": path, "limit": 500, "links": True}, quiet)
        assert page["path"] == path
        names = [row["name"] for row in page["entries"]]
        assert names == sorted(set(names))
