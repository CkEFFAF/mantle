"""Files to and from another device, in parts that the server passes on without keeping them.

This file is both ends: the command line imports it, and a side job runs it on the device with
nothing but its Python, 3.7 or later (``send PATTERN...`` or ``receive FOLDER``).
"""

from __future__ import annotations

import base64
import glob
import hashlib
import json
import os
import shutil
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from typing import IO, Any, Callable, List, Optional, Tuple

PART = 1 << 20
MOST = 500 * PART
GIVE_UP_S = 120
Call = Callable[[str, int, Any], Tuple[int, Any]]


class TransferError(Exception):
    pass


def pack(patterns: List[str], out: IO[bytes], base: str = ".") -> List[str]:
    """Files and folders as one archive. Links are left out: they mean nothing elsewhere."""
    names: List[str] = []
    size = 0

    def keep(info: tarfile.TarInfo) -> Optional[tarfile.TarInfo]:
        return info if info.isreg() or info.isdir() else None

    with tarfile.open(fileobj=out, mode="w:gz", compresslevel=5) as tar:
        for pattern in patterns:
            path = os.path.join(base, os.path.expanduser(pattern))
            found = [path] if os.path.lexists(path) else sorted(glob.glob(path, recursive=True))
            if not found:
                raise TransferError("no such file: %s" % pattern)
            for one in found:
                one = os.path.realpath(one)
                name = os.path.basename(one)
                if name in names:
                    raise TransferError("two files are called %s" % name)
                names.append(name)
                for folder, _, files in os.walk(one) if os.path.isdir(one) else [("", [], [one])]:
                    size += sum(
                        os.path.getsize(os.path.join(folder, f))
                        for f in files
                        if os.path.isfile(os.path.join(folder, f))
                    )
                if size > MOST:
                    raise TransferError("more than 500 MB; copy it another way")
                tar.add(one, arcname=name, filter=keep)
    out.seek(0)
    return names


def unpack(archive: IO[bytes], folder: str, force: bool = False) -> List[str]:
    """Put the files into ``folder``. Nothing outside it is touched, and nothing is replaced
    unless asked."""
    folder = os.path.realpath(os.path.expanduser(folder))
    with tarfile.open(fileobj=archive, mode="r:gz") as tar:
        members = tar.getmembers()
        size = 0
        for m in members:
            parts = m.name.split("/")
            target = os.path.join(folder, *parts)
            if not (m.isreg() or m.isdir()) or m.name.startswith("/") or "\\" in m.name:
                raise TransferError("unexpected entry in the archive")
            if ".." in parts or ":" in parts[0]:
                raise TransferError("unexpected entry in the archive")
            if os.path.realpath(target) != target:
                raise TransferError("%s runs through a link" % m.name)
            if m.isreg() and os.path.exists(target) and not force:
                raise TransferError("%s is already there (--force replaces it)" % target)
            size += m.size
        if size > MOST:
            raise TransferError("more than 500 MB")
        os.makedirs(folder, exist_ok=True)
        done = []
        for m in members:
            target = os.path.join(folder, *m.name.split("/"))
            if m.isdir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            fresh = target + ".mantle-part"
            source = tar.extractfile(m)
            if source is None:
                raise TransferError("unexpected entry in the archive")
            with source, open(fresh, "wb") as out:
                shutil.copyfileobj(source, out, PART)
            os.chmod(fresh, 0o755 if m.mode & 0o100 else 0o644)
            os.replace(fresh, target)
            done.append(target)
    return done


def _again(ask: Callable[[], Any], alive: Callable[[], bool], pause: float) -> Any:
    """Until the other end is ready. ``ask`` returns None for not yet."""
    until = time.monotonic() + GIVE_UP_S
    while True:
        try:
            said = ask()
        except (OSError, urllib.error.URLError):
            said = None
        if said is not None:
            return said
        if alive():
            until = time.monotonic() + GIVE_UP_S
        elif time.monotonic() > until:
            raise TransferError("the other end stopped answering")
        time.sleep(pause)


def send(
    call: Call,
    archive: IO[bytes],
    alive: Callable[[], bool] = lambda: False,
    pause: float = 0.5,
) -> None:
    seq, whole = 0, hashlib.sha256()
    while True:
        block = archive.read(PART)
        whole.update(block)
        last = not block
        data = base64.b64encode(whole.digest() if last else block).decode("ascii")
        body = {"data": data, "last": last}

        def put(seq: int = seq, body: Any = body) -> Optional[bool]:
            status, said = call("PUT", seq, body)
            if status == 204:
                return True
            if status in (409, 429, 502, 503, 504):
                return None
            raise TransferError("the server refused a part (%s)" % status)

        _again(put, alive, pause)
        if last:
            return
        seq += 1


def receive(
    call: Call, out: IO[bytes], alive: Callable[[], bool] = lambda: False, pause: float = 0.5
) -> None:
    seq, whole = 0, hashlib.sha256()
    while True:

        def take(seq: int = seq) -> Any:
            status, said = call("POST", seq, None)
            if status == 200:
                return said if said["data"] is not None else None
            if status in (409, 429, 502, 503, 504):
                return None
            raise TransferError("the server refused a part (%s)" % status)

        said = _again(take, alive, pause)
        data = base64.b64decode(said["data"])
        seq += 1
        if said["last"]:
            if data != whole.digest():
                raise TransferError("the files arrived damaged; nothing was written")
            try:
                call("POST", seq, None)  # The end arrived: the server can let go of it.
            except OSError:
                pass
            out.seek(0)
            return
        whole.update(data)
        out.write(data)


def _device_call(way: str) -> Call:
    env = os.environ
    base = "%s/v1/research/queue/items/%s/parts/%s/" % (
        env["MANTLE_URL"].rstrip("/"),
        env["MANTLE_QUEUE_ITEM"],
        way,
    )

    def call(method: str, seq: int, body: Any) -> Tuple[int, Any]:
        ask = urllib.request.Request(
            base + str(seq),
            None if body is None else json.dumps(body).encode(),
            {
                "Authorization": "Bearer " + env["MANTLE_TOKEN"],
                "Content-Type": "application/json",
            },
            method=method,
        )
        try:
            with urllib.request.urlopen(ask, timeout=60) as reply:
                raw = reply.read()
                return reply.status, json.loads(raw.decode()) if raw else None
        except urllib.error.HTTPError as error:
            return error.code, None

    return call


def main(argv: List[str]) -> int:
    what, force, rest = argv[0], "--force" in argv[1:2], argv[1:]
    rest = rest[1:] if force else rest
    try:
        with tempfile.TemporaryFile() as archive:
            if what == "send":
                names = pack(rest, archive)
                send(_device_call("from-device"), archive)
                print("sent: " + ", ".join(names))
            else:
                receive(_device_call("to-device"), archive)
                print("\n".join(unpack(archive, rest[0], force)))
    except (TransferError, OSError, tarfile.TarError) as error:
        print("mantle: %s" % error)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
