"""Direct copies between two device clients over a real TLS socket (m23 §4)."""

import asyncio
import hashlib
import json
import os
import time
from ipaddress import IPv4Address
from uuid import uuid4

import pytest
from mantle_device import direct
from mantle_device.direct import Address
from mantle_device.files import CHUNK, OperationError, set_allowed
from mantle_device.operations import Operations


@pytest.fixture
def pair(tmp_path, monkeypatch):
    monkeypatch.setattr(direct, "private_address", lambda host: IPv4Address(host))
    devices = []
    for name in ("a", "b"):
        config, root = tmp_path / f"config-{name}", tmp_path / name
        config.mkdir()
        root.mkdir()
        set_allowed(config, [root])
        ops = Operations(config)
        ops._direct.addresses = lambda: [Address("127.0.0.1", 8, "lan")]
        devices.append((ops, root))
    return devices


class Log:
    def __init__(self):
        self.lines = []

    async def __call__(self, level, message):
        assert len(message) <= 4000
        self.lines.append(json.loads(message))

    @property
    def hashes(self):
        return [h for line in self.lines for h in line.get("sha256", [])]


async def quiet(level, message):
    pass


async def prepare(source, target, data):
    (a, root_a), (_, root_b) = source, target
    (root_a / "model.bin").write_bytes(data)
    info = await a.run("files.stat", {"path": str(root_a / "model.bin"), "hash": True}, quiet)
    common = {"transfer_id": str(uuid4()), "size": len(data), "version": info["version"]}
    send = common | {"role": "send", "path": str(root_a / "model.bin")}
    receive = common | {"role": "receive", "path": str(root_b / "new" / "model.bin")}
    return info, send, receive


async def copy(server, client, serving, dialling, offset=0):
    opened = await server.run("transfer.open", {}, quiet)
    served, dialled = Log(), Log()
    results = await asyncio.gather(
        server.run(
            "transfer.serve", serving | {"offset": offset, "ticket": opened["ticket"]}, served
        ),
        client.run(
            "transfer.dial",
            dialling
            | {"offset": offset}
            | {k: opened[k] for k in ("peers", "token", "fingerprint")},
            dialled,
        ),
    )
    return results, served, dialled


@pytest.mark.parametrize("target_serves", [True, False])
async def test_bytes_arrive_staged_with_receipts_and_commit(pair, target_serves):
    source, target = pair
    data = os.urandom(CHUNK * 130 + 17)
    info, send, receive = await prepare(source, target, data)
    if target_serves:
        results, log, _ = await copy(target[0], source[0], receive, send)
    else:
        results, _, log = await copy(source[0], target[0], send, receive)
    assert [r["status"] for r in results] == ["done", "done"]
    assert log.hashes == [
        hashlib.sha256(data[i : i + CHUNK]).hexdigest() for i in range(0, len(data), CHUNK)
    ]
    write = {"path": receive["path"], "transfer_id": receive["transfer_id"], "data": ""}
    status = await target[0].run("files.write", write | {"mode": "status"}, quiet)
    assert status["offset"] == len(data) and status["source"] == info["version"]
    done = await target[0].run(
        "files.write",
        write | {"mode": "commit", "offset": len(data), "sha256": info["content_hash"]},
        quiet,
    )
    assert done["content_hash"] == info["content_hash"]
    assert (target[1] / "new" / "model.bin").read_bytes() == data


async def test_an_interrupted_copy_rewinds_and_continues(pair):
    source, target = pair
    data = os.urandom(CHUNK * 40)
    info, send, receive = await prepare(source, target, data)
    blocks = 0
    real = source[0]._files.block

    def failing(args, offset, length):
        nonlocal blocks
        blocks += 1
        if blocks > 3:
            raise OperationError("version_conflict", "The file changed")
        return real(args, offset, length)

    source[0]._files.block = failing
    opened = await target[0].run("transfer.open", {}, quiet)
    log = Log()
    served, sent = await asyncio.gather(
        target[0].run("transfer.serve", receive | {"offset": 0, "ticket": opened["ticket"]}, log),
        source[0].run(
            "transfer.dial",
            send | {"offset": 0} | {k: opened[k] for k in ("peers", "token", "fingerprint")},
            quiet,
        ),
        return_exceptions=True,
    )
    assert isinstance(sent, OperationError)
    assert served["status"] == "interrupted"
    assert len(log.hashes) == 24
    source[0]._files.block = real
    write = {"path": receive["path"], "transfer_id": receive["transfer_id"], "data": ""}
    back = await target[0].run(
        "files.write", write | {"mode": "rewind", "offset": CHUNK * 10}, quiet
    )
    assert back["offset"] == CHUNK * 10
    assert back["chunk_sha256"] == hashlib.sha256(data[CHUNK * 9 : CHUNK * 10]).hexdigest()
    results, _, log = await copy(source[0], target[0], send, receive, CHUNK * 10)
    assert [r["status"] for r in results] == ["done", "done"] and len(log.hashes) == 30
    await target[0].run(
        "files.write",
        write | {"mode": "commit", "offset": len(data), "sha256": info["content_hash"]},
        quiet,
    )
    assert (target[1] / "new" / "model.bin").read_bytes() == data


async def test_a_wrong_token_or_certificate_moves_nothing(pair, monkeypatch):
    monkeypatch.setattr(direct, "WAIT_S", 1.0)
    source, target = pair
    _, send, receive = await prepare(source, target, b"x" * 100)
    for change in ({"token": "A" * 43}, {"fingerprint": "0" * 64}):
        opened = await target[0].run("transfer.open", {}, quiet)
        served, sent = await asyncio.gather(
            target[0].run(
                "transfer.serve", receive | {"offset": 0, "ticket": opened["ticket"]}, quiet
            ),
            source[0].run(
                "transfer.dial",
                send
                | {"offset": 0}
                | {k: opened[k] for k in ("peers", "token", "fingerprint")}
                | change,
                quiet,
            ),
        )
        assert served["status"] == "unreachable"
        assert sent["status"] in ("unreachable", "interrupted")
    assert not (target[1] / "new").exists()


async def test_unreachable_and_expired_endpoints(pair, monkeypatch):
    monkeypatch.setattr(direct, "DIAL_S", 0.3)
    monkeypatch.setattr(direct, "WAIT_S", 0.1)
    source, target = pair
    _, send, receive = await prepare(source, target, b"x" * 100)
    opened = await target[0].run("transfer.open", {}, quiet)
    await asyncio.sleep(0.2)
    reply = await target[0].run(
        "transfer.serve", receive | {"offset": 0, "ticket": opened["ticket"]}, quiet
    )
    assert reply == {"status": "unreachable"}
    dial = send | {"offset": 0} | {k: opened[k] for k in ("peers", "token", "fingerprint")}
    assert await source[0].run("transfer.dial", dial, quiet) == {"status": "unreachable"}
    target[0]._direct.addresses = lambda: []
    assert await target[0].run("transfer.open", {}, quiet) == {"peers": []}


async def test_paths_stay_inside_the_allowed_folders(pair, tmp_path):
    source, target = pair
    _, send, receive = await prepare(source, target, b"x" * 100)
    outside = receive | {"path": str(tmp_path / "elsewhere.bin")}
    opened = await target[0].run("transfer.open", {}, quiet)
    served, _ = await asyncio.gather(
        target[0].run("transfer.serve", outside | {"offset": 0, "ticket": opened["ticket"]}, quiet),
        source[0].run(
            "transfer.dial",
            send | {"offset": 0} | {k: opened[k] for k in ("peers", "token", "fingerprint")},
            quiet,
        ),
        return_exceptions=True,
    )
    assert isinstance(served, OperationError) and served.code == "forbidden"
    assert not (tmp_path / "elsewhere.bin").exists()


@pytest.mark.parametrize(
    "change",
    [
        {"offset": 3},
        {"offset": 200},
        {"role": "both"},
        {"peers": [{"host": "8.8.8.8", "port": 5000}]},
        {"peers": [{"host": "192.168.1.5", "port": 80}]},
        {"token": "short"},
    ],
)
async def test_bad_requests(pair, monkeypatch, change):
    monkeypatch.undo()
    source, target = pair
    _, send, _ = await prepare(source, target, b"x" * 100)
    good = {"offset": 0, "peers": [], "token": "A" * 43, "fingerprint": "0" * 64}
    with pytest.raises(OperationError) as refused:
        await source[0].run("transfer.dial", send | good | change, quiet)
    assert refused.value.code == "validation_failed"


def test_local_network_comes_before_an_overlay(monkeypatch):
    copies = direct.DirectCopies(
        None,
        addresses=lambda: [
            Address("192.168.192.5", 24, "overlay"),
            Address("192.168.3.30", 24, "lan"),
        ],
    )
    peers = [
        {"host": "192.168.192.218", "port": 5001, "kind": "lan"},
        {"host": "10.1.1.1", "port": 5002, "kind": "lan"},
        {"host": "192.168.3.40", "port": 5003, "kind": "lan"},
    ]
    assert [(rank, port) for rank, _, port in copies._ranked(peers)] == [
        (0, 5003),
        (1, 5002),
        (2, 5001),
    ]


async def test_direct_copy_speed(pair):
    source, target = pair
    data = os.urandom(CHUNK * 8) * 32  # 128 MiB
    _, send, receive = await prepare(source, target, data)
    started = time.perf_counter()
    results, _, _ = await copy(target[0], source[0], receive, send)
    speed = len(data) / (time.perf_counter() - started) / 1e6
    print(f"direct copy = {speed:.0f} MB/s")
    assert [r["status"] for r in results] == ["done", "done"]
