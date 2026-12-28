"""Items that pin a commit run on any GPU device holding the repository (m32 §4.18)."""

import subprocess
from pathlib import Path
from uuid import UUID

import pytest
from mantle_sdk._worker import CheckoutError, checkout

from mantle.research.queue import fits
from mantle.substrate.research_protocol import Repo
from mantle.substrate.research_queue_protocol import GpuStatus, InvalidQueue, QueueItem, check_item
from tests.unit.test_research_services import DEVICE, ME, SCOPE, Lab

OTHER_DEVICE = UUID(int=0xD2)
COMMIT = "b" * 40


def _item(**resources: object) -> QueueItem:
    return QueueItem(UUID(int=1), SCOPE, UUID(int=2), "python train.py", ".", resources=resources)


def test_pinned_items_go_only_to_devices_with_the_repository() -> None:
    free = [
        GpuStatus(DEVICE, 0, "GPU", "g0", 0, 0, 24576),
        GpuStatus(DEVICE, 1, "GPU", "g1", 0, 0, 24576),
    ]
    pinned = _item(gpus=2, code={"repo": "core", "commit": COMMIT})
    assert fits(pinned, DEVICE, free, {"core": {DEVICE, OTHER_DEVICE}}) == (0, 1)
    assert fits(pinned, DEVICE, free, {"core": {OTHER_DEVICE}}) is None
    assert fits(pinned, DEVICE, free, {}) == (0, 1)  # not registered anywhere: no restriction
    assert fits(_item(gpus=3), DEVICE, free) is None


def test_code_spec_is_checked() -> None:
    check_item(_item(code={"repo": "core", "commit": COMMIT}))
    for bad in (
        {"repo": "core", "commit": "HEAD"},
        {"repo": "", "commit": COMMIT},
        {"repo": "core"},
    ):
        with pytest.raises(InvalidQueue):
            check_item(_item(code=bad))


async def test_claim_hands_the_worker_commit_and_local_path() -> None:
    lab = Lab()
    v = await lab.variant()
    await lab.archive.store.save_repo(
        ME, Repo(UUID(int=0xA1), SCOPE, "core", DEVICE, "~/core"), lab.clock.now()
    )
    await lab.archive.store.save_repo(
        ME, Repo(UUID(int=0xA2), SCOPE, "core", OTHER_DEVICE, "/data/core"), lab.clock.now()
    )
    await lab.queue.submit(
        ME,
        SCOPE,
        v.id,
        "python train.py",
        ".",
        resources={"gpus": 1, "code": {"repo": "core", "commit": COMMIT}},
    )
    await lab.idle()
    claim = await lab.queue.claim(ME, SCOPE, DEVICE)
    assert claim is not None
    assert claim.env["MANTLE_CODE_REPO"] == "core"
    assert claim.env["MANTLE_CODE_COMMIT"] == COMMIT
    assert claim.env["MANTLE_CODE_PATH"] == "~/core"


def _git(path: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(path), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def test_checkout_fetches_a_commit_pushed_from_another_device(tmp_path: Path) -> None:
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _git(origin, "config", "user.email", "t@example.invalid")
    _git(origin, "config", "user.name", "t")
    (origin / "train.py").write_text("print('v1')\n")
    _git(origin, "add", ".")
    _git(origin, "commit", "-qm", "v1")
    gpu = tmp_path / "gpu"
    subprocess.run(["git", "clone", "-q", str(origin), str(gpu)], check=True)
    (origin / "sub").mkdir()
    (origin / "train.py").write_text("print('v2')\n")
    (origin / "sub" / "x.txt").write_text("x")
    _git(origin, "add", ".")
    _git(origin, "commit", "-qm", "v2")
    commit = _git(origin, "rev-parse", "HEAD")
    work = checkout(str(gpu), commit, "0190abcd-0000", "sub")
    assert work == gpu / ".mantle" / "runs" / "0190abcd-0000" / "sub"
    assert (work.parent / "train.py").read_text() == "print('v2')\n"
    assert (gpu / "train.py").read_text() == "print('v1')\n"  # the device's checkout is untouched
    assert checkout(str(gpu), commit, "0190abcd-0000", ".") == work.parent  # reused
    first = _git(origin, "rev-parse", "HEAD~1")
    # Items of the same minute begin alike, and must not share a folder.
    other = checkout(str(gpu), first, "0190abcd-0001", ".")
    assert (other / "train.py").read_text() == "print('v1')\n"
    with pytest.raises(CheckoutError, match="另一个提交"):
        checkout(str(gpu), first, "0190abcd-0000", ".")
    with pytest.raises(CheckoutError, match="找不到提交"):
        checkout(str(gpu), "c" * 40, "0190ffff", ".")
    with pytest.raises(CheckoutError, match="相对路径"):
        checkout(str(gpu), commit, "0190eeee", "../escape")
    with pytest.raises(CheckoutError, match="没有登记"):
        checkout(None, commit, "0190dddd", ".")
