"""What a bot changed: before the run against after it, however the agent reports its edits."""

import base64
from pathlib import Path

import pytest
from mantle_device.changes import MAX_DIFF, ChangeLog, compare
from mantle_device.files import set_allowed
from mantle_device.operations import Operations


@pytest.fixture
def log(tmp_path: Path) -> ChangeLog:
    def inside(raw: object) -> Path:
        path = Path(str(raw))
        if not path.is_relative_to(tmp_path):
            raise ValueError
        return path

    return ChangeLog(tmp_path, inside)


def _edit(path: str, old: str | None, new: str, status: str = "completed") -> dict[str, object]:
    return {
        "toolCallId": "t",
        "kind": "edit",
        "status": status,
        "locations": [{"path": path}],
        "content": [{"type": "diff", "path": path, "oldText": old, "newText": new}],
    }


def test_several_edits_become_one_diff_with_real_line_numbers(
    log: ChangeLog, tmp_path: Path
) -> None:
    file = tmp_path / "a.py"
    file.write_text("".join(f"line {n}\n" for n in range(1, 31)))
    assert log.update(_edit("a.py", "line 20", "line twenty", "pending")) == []
    file.write_text(file.read_text().replace("line 20", "line twenty"))
    assert log.update(_edit("a.py", "line 20", "line twenty")) == [
        {"path": str(file), "op": "edit", "added": 1, "removed": 1}
    ]
    # This one is only named after it happened; the text before the run is already known.
    file.write_text(file.read_text() + "end\n")
    log.update(_edit(str(file), "", "end\n"))
    (item,) = log.report()
    assert (item["added"], item["removed"]) == (2, 1)
    assert "@@ -17,7 +17,7 @@\n line 17" in str(item["diff"])
    assert "-line 20\n+line twenty" in str(item["diff"]) and "+end" in str(item["diff"])


def test_created_deleted_late_and_unreadable_files(log: ChangeLog, tmp_path: Path) -> None:
    new, gone, late, image = (tmp_path / n for n in ("new.md", "gone.txt", "late.txt", "x.png"))
    gone.write_text("bye\n")
    image.write_bytes(b"\x89PNG\0")
    log.update(_edit("new.md", None, "# hi\n", "pending"))
    new.write_text("# hi\n")
    log.update(_edit("new.md", None, "# hi\n"))
    remove = {"kind": "delete", "locations": [{"path": "gone.txt"}], "toolCallId": "d"}
    log.update({**remove, "status": "in_progress"})
    gone.unlink()
    log.update({"toolCallId": "d", "status": "completed"})
    # Named only once it was done: the reported edit is taken back out to find the old text.
    late.write_text("one\nTWO\n")
    log.update(_edit("late.txt", "two", "TWO"))
    log.update({"toolCallId": "i", "kind": "edit", "locations": [{"path": "x.png"}]})
    log.update({"toolCallId": "i", "status": "completed"})
    log.update(_edit("/etc/hostname", None, "no"))
    log.update({**_edit("late.txt", "x", "y"), "status": "failed"})
    found = {Path(str(i["path"])).name: i for i in log.report()}
    assert {n: (i["op"], i.get("added"), i.get("removed")) for n, i in found.items()} == {
        "new.md": ("create", 1, 0),
        "gone.txt": ("delete", 0, 1),
        "late.txt": ("edit", 1, 1),
        "x.png": ("edit", None, None),
    }


def test_an_edit_that_was_undone_is_not_reported(log: ChangeLog, tmp_path: Path) -> None:
    file = tmp_path / "a.txt"
    file.write_text("same\n")
    log.update(_edit("a.txt", "same", "other", "pending"))
    file.write_text("other\n")
    log.update(_edit("a.txt", "same", "other"))
    file.write_text("same\n")
    log.update(_edit("a.txt", "other", "same"))
    assert log.report() == []


def test_a_huge_change_is_counted_but_cut() -> None:
    added, removed, diff, cut = compare("", "x" * 50 + "\n" + "y\n" * 9000)
    assert (added, removed, cut) == (9001, 0, True)
    assert len(diff) <= MAX_DIFF


async def test_a_plain_write_reports_its_change_only_when_asked(tmp_path: Path) -> None:
    config, work = tmp_path / "config", tmp_path / "work"
    config.mkdir()
    work.mkdir()
    set_allowed(config, [work])
    ops = Operations(config)

    async def write(mode: str, text: str, **more: object) -> dict[str, object]:
        data = base64.b64encode(text.encode()).decode()
        args = {"path": str(work / "a.txt"), "data": data, "mode": mode, **more}

        async def quiet(level: str, message: str) -> None: ...

        return await ops.run("files.write", args, quiet)  # type: ignore[return-value]

    assert "change" not in await write("create", "a\n")
    changed = [await write(m, t, diff=True) for m, t in (("append", "b\n"), ("overwrite", "c\n"))]
    assert [(c["change"]["added"], c["change"]["removed"]) for c in changed] == [(1, 0), (1, 2)]  # type: ignore[index]
    assert (work / "a.txt").read_text() == "c\n"
