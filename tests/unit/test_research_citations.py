"""A quote is found in its source before it gets a mark, and looked for again when shown (0019 §4)."""

import base64
import json
from collections.abc import Mapping
from dataclasses import replace
from typing import Any
from uuid import UUID

import pytest
from pydantic import JsonValue

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.fakes import FakeClock
from mantle.gateway.routes import research_refs
from mantle.gateway.routes.devices import registry
from mantle.gateway.routes.sharing import sharing_store
from mantle.research.citations import Citations, NoSource, NotQuoted, find, nearest
from mantle.runtime import devices
from mantle.runtime.devices import InvokeOutcome
from mantle.runtime.research_policy import CITE, research_category
from mantle.runtime.research_tools import _valid
from mantle.runtime.tools import ToolContext, ToolError
from mantle.substrate.device_access_protocol import FolderGrant
from mantle.substrate.research_citations_fakes import InMemoryCitationStore
from mantle.substrate.research_citations_protocol import (
    MAX_MARKS,
    Citation,
    Material,
    mark_numbers,
    marks_in,
)
from mantle.substrate.research_refs_protocol import RefEntry
from tests.unit.test_agent_looks import ALICE, LAPTOP, SERVER, START, Look
from tests.unit.test_agent_looks import look as look
from tests.unit.test_research_routes import Gateway
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, SCOPE

BOT, PAPER, RUN, FINDING, BOX = (UUID(int=n) for n in range(9101, 9106))
PARA = "We gate the loss\nof every tail class."


def materials() -> list[Material]:
    return [
        Material(
            RefEntry("paper", PAPER, f"paper:{PAPER}", "Gated"),
            (("s-1.p1", "Introduction."), ("s-1.p2", PARA)),
        ),
        Material(
            RefEntry("run", RUN, f"run:{RUN}", "seed 0"),
            (("", "seed 0"), ("", "optimizer = adamw")),
            {"val/mR": (0.41237, 0.1, 0.45), "lr": (0.0001,)},
        ),
        Material(RefEntry("finding", FINDING, "F-01", "召回下降"), (("", "尾部召回下降 3 点"),)),
    ]


@pytest.fixture
def store() -> InMemoryCitationStore:
    return InMemoryCitationStore({(ME.user_id, SCOPE): materials()})


@pytest.fixture
def citations(store: InMemoryCitationStore) -> Citations:
    numbers = iter(range(9200, 9300))
    return Citations(store, FakeClock(START), lambda: UUID(int=next(numbers)))


def test_marks_are_numbers_and_inferences() -> None:
    assert mark_numbers("s3") == (3,)
    assert mark_numbers("推论:s3,s5") == mark_numbers("推论： s3 ，s5") == (3, 5)
    for other in ("1", "s0", "note", "s3 s5", "推论", "推论:3"):
        assert mark_numbers(other) is None
    assert marks_in("a[^s3] b[^推论:s5,s3] c[^s3] [^1] s9") == [3, 5]


def test_a_quote_is_found_across_line_breaks_and_the_closest_line_is_offered() -> None:
    assert find(PARA, "gate the  loss of every") == (3, 25)
    assert find(PARA, "gates the loss") is None
    assert find(PARA, "a.*") is None and find(PARA, "  ") is None
    assert nearest("first\nval scenes: 1,335\nlast", "val scenes 1335") == "val scenes: 1,335"
    assert nearest("nothing alike", "完全不同的一句话") == ""


async def test_the_mark_keeps_the_words_of_the_source_and_where_they_stand(
    citations: Citations,
) -> None:
    async def cite(ref: str, quote: str) -> Citation:
        return await citations.quote_object(ME, SCOPE, BOT, ref, quote)

    first = await cite(f"paper:{PAPER}#s-1.p2", "gate the loss of")
    assert (first.number, first.quote) == (1, "gate the loss\nof")
    # Without a paragraph the one that says it is found.
    assert (await cite(f"[[paper:{PAPER}]]", "Introduction.")).ref == f"paper:{PAPER}#s-1.p1"
    # The same words of the same source keep their mark.
    assert (await cite(f"paper:{PAPER}#s-1.p2", "gate the loss of")).number == 1
    for quote, kept in (
        ("val/mR", "val/mR = 0.41237"),
        ("val/mR = 0.412", "val/mR = 0.41237"),
        ("val/mR: 41.2%", "val/mR = 0.41237"),
        ("val/mR = 0.45", "val/mR = 0.45"),  # Its best value counts too.
        ("lr = 1e-4", "lr = 0.0001"),
        ("optimizer = adamw", "optimizer = adamw"),
    ):
        assert (await cite(f"run:{RUN}", quote)).quote == kept
    assert (await cite("F-01", "尾部召回下降")).ref == "F-01"


async def test_what_the_source_does_not_say_gets_no_mark(
    citations: Citations, store: InMemoryCitationStore
) -> None:
    for ref, quote in (
        (f"paper:{PAPER}#s-1.p1", "gate the loss"),
        (f"run:{RUN}", "val/mR = 0.42"),
        (f"run:{RUN}", "val/mR = 41.2"),
        (f"run:{RUN}", "test/mR"),
        ("F-01", "尾部召回上升"),
    ):
        with pytest.raises(NotQuoted):
            await citations.quote_object(ME, SCOPE, BOT, ref, quote)
    with pytest.raises(NotQuoted) as caught:
        await citations.quote_object(ME, SCOPE, BOT, f"run:{RUN}", "val/mR = 0.52")
    assert "val/mR = 0.41237" in caught.value.near
    for missing in ("F-99", "not a ref", f"run:{PAPER}"):
        with pytest.raises(NoSource):
            await citations.quote_object(ME, SCOPE, BOT, missing, "x")
    assert not store.rows


async def test_a_file_keeps_its_line_and_hash(citations: Citations) -> None:
    text = "import csv\n\nrows = 1335\n"
    kept = await citations.quote_file(
        ME, SCOPE, BOT, (BOX, "GPU"), "/w/count.py", text, "rows  = 1335"
    )
    assert (kept.line, kept.quote, kept.device_id, kept.device_name) == (
        3,
        "rows = 1335",
        BOX,
        "GPU",
    )
    assert kept.sha256 and len(kept.sha256) == 64
    with pytest.raises(NotQuoted):
        await citations.quote_file(ME, SCOPE, BOT, (BOX, "GPU"), "/w/count.py", text, "rows = 9")


async def test_a_cited_file_outlives_its_device(
    citations: Citations, store: InMemoryCitationStore
) -> None:
    text = "import csv\n\nrows = 1335\n"
    kept = await citations.quote_file(
        ME, SCOPE, BOT, (BOX, "GPU"), "/w/count.py", text, "rows = 1335"
    )
    assert kept.kept and await citations.copy(ME, SCOPE, 1) == (kept, text)
    store.rows[ME.user_id][0] = replace(kept, device_id=None)
    [shown] = await citations.show(ME, SCOPE, [1])
    assert shown.state == "checked"
    # Cited before copies were kept: read once more, and kept if the words are still there.
    await store.keep(ME, replace(kept, id=PAPER, path="/w/old.py", sha256="a" * 64))
    [old] = await citations.without_copy(ME, SCOPE, [1, 2])
    assert (old.number, old.kept) == (2, False)
    assert await citations.keep_copy(ME, old, "rows = 9") is None
    saved = await citations.keep_copy(ME, old, "\nrows = 1335")
    assert saved and (saved.number, saved.line, saved.kept) == (2, 2, True)
    assert await citations.without_copy(ME, SCOPE, [1, 2]) == []


async def test_a_draft_has_only_marks_that_were_given(citations: Citations) -> None:
    await citations.quote_object(ME, SCOPE, BOT, "F-01", "尾部召回下降")
    for fine in ("没有出处的一句。", "下降[^s1]，所以[^推论:s1]。", "见 [[F-01]] 与 [1]。"):
        assert await citations.problem(ME, SCOPE, fine) is None
    for text, why in (
        ("下降〔引〕", "〔引〕"),
        ("下降【引3】", "【引3】"),
        ("〔推论〕因此", "〔推论〕"),
        ("下降[^1]", "[^1]"),
        ("下降[^s2]，[^s1]", "[^s2]"),
    ):
        found = await citations.problem(ME, SCOPE, text)
        assert found and why in found and "research.cite" in found
    many = " ".join(f"[^s{n}]" for n in range(1, MAX_MARKS + 5))
    assert "[^s2]" in (await citations.problem(ME, SCOPE, many) or "")


async def test_a_source_is_compared_again_when_shown(
    citations: Citations, store: InMemoryCitationStore
) -> None:
    await citations.quote_object(ME, SCOPE, BOT, "F-01", "尾部召回下降")
    await citations.quote_object(ME, SCOPE, BOT, f"run:{RUN}", "val/mR = 0.412")
    await citations.quote_file(ME, SCOPE, BOT, (BOX, "GPU"), "/w/a", "x = 1", "x = 1")
    shown = await citations.show(ME, SCOPE, [3, 2, 1, 9])
    assert [(s.citation.number, s.state) for s in shown] == [
        (1, "checked"),
        (2, "checked"),
        (3, "checked"),
    ]
    assert shown[0].entry and shown[0].entry.title == "召回下降" and shown[2].entry is None
    paper, run, finding = materials()
    changed = Material(finding.entry, (("", "改写了"),))
    store.materials[ME.user_id, SCOPE] = [paper, changed]
    assert [s.state for s in await citations.show(ME, SCOPE, [1, 2])] == ["changed", "gone"]


def test_the_tool_takes_one_source() -> None:
    assert research_category(CITE) == "read"
    assert _valid(CITE, {"ref": "F-01", "quote": "x"})
    assert _valid(CITE, {"path": "/a", "quote": "x"})
    assert _valid(CITE, {"device": "GPU", "path": "/a", "quote": "x"})
    for args in (
        {"quote": "x"},
        {"ref": "F-01", "path": "/a", "quote": "x"},
        {"ref": "F-01", "device": "GPU", "quote": "x"},
        {"ref": "F-01", "quote": " "},
        {"path": "/a", "quote": "x" * 1001},
    ):
        assert not _valid(CITE, dict[str, JsonValue](args))


# Reading a whole file on a device -----------------------------------------------------------


async def _whole(look: Look, monkeypatch: pytest.MonkeyPatch, device: UUID) -> Any:
    text = "甲乙丙丁" * 5
    monkeypatch.setattr(devices, "WHOLE_CHUNK", 16)  # Cuts through a character.

    async def invoke(
        _ctx: object, target: UUID, op: str, args: Mapping[str, JsonValue], **_: Any
    ) -> InvokeOutcome:
        look.bridge.calls.append((target, op, str(args["path"])))
        look.bridge.args = dict(args)
        start = int(str(args["offset"]))
        piece = text.encode()[start : start + int(str(args["length"]))]
        data = base64.b64encode(piece).decode()
        eof = start + len(piece) >= len(text.encode())
        return InvokeOutcome(
            True, {"data": data, "eof": eof, "offset": start, "version": "v1", "size": 60}
        )

    monkeypatch.setattr(look.bridge, "invoke", invoke)
    tool = look.calls._registry.get("device.read")
    bot = await look.calls._bots.get(ALICE, look.run.bot_id)
    task = await look.tasks.get(ALICE, look.run.task_id)
    assert tool and bot and task
    call = ToolContext(
        ALICE, bot, task, look.run, trust="untrusted", tainted_by=(f"device:{LAPTOP}",)
    )
    result = await tool.handler(call, {"device": str(device), "path": "/work/a", "whole": True})
    assert result.question or result.content == text
    return result


async def test_a_long_file_is_read_whole_under_one_permission(
    look: Look, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = await _whole(look, monkeypatch, SERVER)
    assert asked.question and not look.bridge.calls
    await look.grant("/work")
    await _whole(look, monkeypatch, SERVER)
    assert len(look.bridge.calls) == 4 and look.bridge.args["version"] == "v1"
    assert "whole" not in look.bridge.args
    monkeypatch.setattr(devices, "MAX_WHOLE", 32)
    with pytest.raises(ToolError, match="longer than"):
        await _whole(look, monkeypatch, SERVER)
    # The model itself cannot ask for it.
    refused = await look("device.read", device=str(SERVER), path="/work/a", whole=True)
    assert not refused.ok


async def test_an_agent_quotes_files_of_its_own_folder_without_a_second_grant(
    look: Look, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (await _whole(look, monkeypatch, LAPTOP)).question
    for number, device in ((6200, LAPTOP), (6201, SERVER)):
        await look.access.grant(
            ALICE, FolderGrant(UUID(int=number), device, "/work", "agent", None, None, START)
        )
    assert not (await _whole(look, monkeypatch, LAPTOP)).question
    # Being allowed to start an agent elsewhere is not being allowed to read there.
    assert (await _whole(look, monkeypatch, SERVER)).question


async def test_the_owner_opens_and_keeps_copies(
    api: Gateway, citations: Citations, store: InMemoryCitationStore, monkeypatch: Any
) -> None:
    api.app.dependency_overrides[research_refs.citations] = lambda: citations
    api.app.dependency_overrides[registry] = lambda: None
    api.app.dependency_overrides[sharing_store] = lambda: None
    for n, path in enumerate(("/w/a.py", "/w/gone.py", "/w/new.py"), 1):
        await store.keep(
            ME,
            Citation(
                UUID(int=9300 + n), SCOPE, BOT, "x = 1", START, device_id=BOX, path=path, line=1
            ),
        )

    async def read(request: object, device: UUID, principal: object, path: str, *_: object) -> str:
        if path == "/w/gone.py":
            raise MantleError(ErrorCode.DEVICE_UNAVAILABLE, "Device offline", status_code=503)
        return "\nx = 1" if path == "/w/a.py" else "x = 2"

    monkeypatch.setattr(research_refs, "read_text", read)
    body: dict[str, Any] = {"scope": SCOPE, "numbers": [1, 2, 3]}
    one = {"scope": SCOPE, "number": 1}
    api.token("experiments.read", "files.read")
    assert (await api.client.post("refs/citations/keep", json=body)).status_code == 401
    assert (await api.client.post("refs/citations/copy", json=one)).status_code == 401
    api.browser()
    assert (await api.client.post("refs/citations/copy", json=one)).status_code == 404
    done = await api.client.post("refs/citations/keep", json=body)
    assert done.json() == {"kept": [1], "changed": [3], "failed": [2]}
    copy = await api.client.post("refs/citations/copy", json=one)
    assert (copy.json()["name"], copy.json()["text"], copy.json()["line"]) == ("a.py", "\nx = 1", 2)
    [first, *_] = (await api.client.post("refs/citations", json=body)).json()
    assert first["kept"] is True
    foreign = {"scope": SCOPE.replace(str(ME.user_id), str(UUID(int=77)))}
    for at, sent in (("keep", body), ("copy", one)):
        refused = await api.client.post(f"refs/citations/{at}", json=sent | foreign)
        assert refused.status_code == 404


# What the browser gets ----------------------------------------------------------------------


async def test_marks_are_resolved_for_the_owner_only(api: Gateway, citations: Citations) -> None:
    api.app.dependency_overrides[research_refs.citations] = lambda: citations
    await citations.quote_object(ME, SCOPE, BOT, "F-01", "尾部召回下降")
    await citations.quote_file(ME, SCOPE, BOT, (BOX, "GPU"), "/w/a.py", "x = 1", "x = 1")
    body: dict[str, Any] = {"scope": SCOPE, "numbers": [2, 1, 7]}
    api.token("experiments.read")
    assert (await api.client.post("refs/citations", json=body)).status_code == 401
    api.browser()
    reply = await api.client.post("refs/citations", json=body)
    assert reply.status_code == 200 and reply.headers["Cache-Control"] == "private, no-store"
    first, second = reply.json()
    assert (first["number"], first["state"], first["object"]["ref"]) == (1, "checked", "F-01")
    assert second["object"] is None and (second["path"], second["line"]) == ("/w/a.py", 1)
    assert second["device_id"] == str(BOX) and second["quote"] == "x = 1"
    for bad in ([], [0], ["s1"], [1] * (MAX_MARKS + 1)):
        assert (
            await api.client.post("refs/citations", json=body | {"numbers": bad})
        ).status_code == 422
    foreign = SCOPE.replace(str(ME.user_id), str(UUID(int=77)))
    refused = await api.client.post("refs/citations", json=body | {"scope": foreign})
    assert refused.status_code == 404
    assert "x = 1" not in json.dumps(refused.json())
