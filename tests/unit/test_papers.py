"""Paper import: the LaTeX and PDF readers, the parse job, bot tools and the arXiv client."""

import asyncio
import gzip
import io
import json
import tarfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx2
import pytest
from PIL import Image

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.research.arxiv import Fetched, FetchFailed, fetch_arxiv
from mantle.research.paper_blocks import Raw, RawPaper, Unreadable, build, clean
from mantle.research.paper_latex import read_latex, unpack
from mantle.research.paper_pdf import read_pdf
from mantle.research.paper_worker import run
from mantle.research.papers import (
    AssistFailed,
    Output,
    Papers,
    Report,
    SourceFile,
    question_text,
    run_engine,
    select,
)
from mantle.substrate.papers_fakes import InMemoryPaperStore
from mantle.substrate.papers_protocol import (
    Block,
    InvalidPaper,
    Paper,
    PaperConflict,
    PaperNotFound,
    Parsed,
    arxiv_id,
)

NOW = datetime(2026, 12, 22, tzinfo=UTC)
ME, THEM = TenantContext(UUID(int=1)), TenantContext(UUID(int=2))
FILLER = " ".join(f"Sentence number {i} explains the method in ordinary words." for i in range(12))
TEX = (
    r"""
\documentclass{article}
\newcommand{\model}{SceneNet}
\newcommand{\vect}[1]{\mathbf{#1}}
\title{\model: A Small Paper}
\author{Ada Example \and Bo Example}
\begin{document}
\maketitle
\begin{abstract}We present \model. It costs \$5.\end{abstract}
\section{Introduction}\label{sec:intro}
"""
    + FILLER
    + r"""
As shown in Section~\ref{sec:method} and Eq.~\eqref{eq:loss}, we follow \cite{one,two}.

% a comment that must vanish
\section{Method}\label{sec:method}
\subsection{Loss}
We minimise $\vect{x}^2$ directly. """
    + FILLER
    + r"""
\begin{equation}\label{eq:loss}
L = \vect{x}^\top \vect{x}
\end{equation}
\begin{figure}\includegraphics[width=\linewidth]{img/fig}\caption{The pipeline.}\label{fig:p}\end{figure}
\begin{table}\caption{Results.}\begin{tabular}{lr}\toprule Name & Score \\ \midrule
\model & \textbf{71.2} \\ \bottomrule\end{tabular}\end{table}
\begin{thebibliography}{9}
\bibitem{one} A. One. First work. 2020.
\bibitem{two} B. Two. Second work. 2021.
\end{thebibliography}
\end{document}
"""
)


def png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (64, 32), "white").save(out, "PNG")
    return out.getvalue()


def bundle(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


SOURCE = bundle({"main.tex": TEX.encode(), "img/fig.png": png()})


def pdf(pages: list[list[tuple[int, int, int, str]]], cmap: bytes = b"") -> bytes:
    """A minimal PDF: each line is (x, y, size, text). ``cmap`` says which text the codes mean."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b""]
    objects[2] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    kids = []
    for lines in pages:
        body = "\n".join(f"BT /F1 {s} Tf {x} {y} Td ({t}) Tj ET" for x, y, s, t in lines).encode()
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(body), body))
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R "
            b"/Resources << /Font << /F1 3 0 R >> >> >>" % len(objects)
        )
        kids.append(b"%d 0 R" % len(objects))
    if cmap:
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(cmap), cmap))
        objects[2] = objects[2][:-2] + b"/ToUnicode %d 0 R >>" % len(objects)
    objects[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(kids), len(kids))
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, data in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, data)
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (
        len(objects) + 1,
        start,
    )
    return bytes(out)


def prose(top: int, tag: str) -> list[tuple[int, int, int, str]]:
    return [
        (72, top - 14 * i, 10, f"{tag} line {i} of the running text goes on for most of the width,")
        for i in range(16)
    ]


PDF = pdf(
    [
        [
            (150, 720, 18, "A Paper Made For Tests"),
            (72, 660, 14, "1 Introduction"),
            *prose(640, "First"),
            (72, 380, 14, "2 Method"),
            *prose(360, "Second"),
        ],
        [(72, 720, 14, "3 Results"), *prose(700, "Third")],
    ]
)


async def quiet(_stage: str, _done: float) -> None:
    return None


def service(
    store: InMemoryPaperStore,
    fetched: Fetched | Exception | None = None,
    engine: Callable[..., object] = run_engine,
) -> Papers:
    async def fetch(_key: str) -> Fetched:
        if isinstance(fetched, Exception):
            raise fetched
        return fetched or Fetched(SOURCE, None)

    async def load(ctx: TenantContext, entry: UUID, content: bool) -> SourceFile:
        if ctx != ME or entry != UUID(int=9):
            raise PaperNotFound
        return SourceFile("Notes.pdf", "a" * 64, len(PDF), PDF if content else None)

    return Papers(store, uuid4, lambda: NOW, load, fetch, engine)


def test_latex_keeps_structure_formulas_tables_and_references() -> None:
    raw = read_latex(unpack(SOURCE))
    assert raw.title == "SceneNet: A Small Paper"
    assert list(raw.authors) == ["Ada Example", "Bo Example"]
    blocks = {b.anchor: b for b in build(raw)}
    assert blocks["s-1"].text == "Introduction" and blocks["s-2-1"].section_no == "2.1"
    text = " ".join(b.text for b in blocks.values())
    assert "comment that must vanish" not in text and "\\model" not in text
    assert "Section 2" in text and "[1, 2]" in text and r"\$5" in text
    assert r"$\mathbf{x}^2$" in text
    assert r"\mathbf{x}^\top" in (blocks["eq-1"].latex or "")
    assert blocks["fig-1"].caption == "The pipeline."
    assert "71.2" in str(blocks["tab-1"].cells)
    assert "Second work" in blocks["ref-2"].text


def test_anchors_do_not_move_when_the_same_paper_is_read_again() -> None:
    first = [b.anchor for b in build(read_latex(unpack(SOURCE)))]
    assert first == [b.anchor for b in build(read_latex(unpack(SOURCE)))]
    assert len(set(first)) == len(first)


def test_a_bundle_cannot_escape_or_explode() -> None:
    files = unpack(bundle({"../../etc/x.tex": b"no", "main.tex": TEX.encode()}))
    assert all(".." not in name and not name.startswith("/") for name in files)
    assert unpack(gzip.compress(TEX.encode()))
    with pytest.raises(Unreadable):
        unpack(gzip.compress(b"\0" * 400_000_000, 9))
    loop = {"main.tex": rb"\documentclass{article}\def\a{\a\a}\begin{document}\a\end{document}"}
    try:
        read_latex(loop)
    except Unreadable:
        pass


async def test_the_child_process_reads_latex_and_pdf() -> None:
    seen: list[str] = []

    async def report(stage: str, _done: float) -> None:
        seen.append(stage)

    out = await run_engine(Fetched(SOURCE, None), report)
    assert out.data.get("error") is None and out.data["parser"] == "latex"
    assert len(out.images) == 1 and seen
    out = await run_engine(Fetched(None, PDF), quiet)
    assert out.data.get("error") is None and out.data["page_count"] == 2
    headings = [
        i["text"]
        for i in out.data["items"]  # type: ignore[union-attr]
        if i["kind"] == "heading"
    ]
    assert headings == ["Introduction", "Method", "Results"]
    bad = await run_engine(Fetched(None, b"%PDF-1.4 broken"), quiet)
    assert bad.data["error"]


async def test_adding_the_same_paper_twice_returns_the_first() -> None:
    store = InMemoryPaperStore()
    papers = service(store)
    made, created = await papers.add(ME, link="https://arxiv.org/abs/2004.03967v2")
    assert created and made.year == 2020 and made.parse_status == "pending"
    again, created = await papers.add(ME, link="2004.03967")
    assert not created and again.id == made.id
    other, created = await papers.add(THEM, link="2004.03967")
    assert created and other.id != made.id
    for bad in ({}, {"link": "https://example.com/x.pdf"}, {"link": "10.1000/182"}):
        with pytest.raises(InvalidPaper):
            await papers.add(ME, **bad)
    with pytest.raises(PaperNotFound):
        await papers.add(THEM, entry_id=UUID(int=9))


async def test_the_job_stores_a_readable_paper_and_can_run_again() -> None:
    store = InMemoryPaperStore()
    papers = service(store)
    paper, _ = await papers.add(ME, link="2004.03967")
    for _ in range(2):
        await papers.parse(ME, paper.id)
    done = await store.get(ME, paper.id)
    assert done.parse_status == "ready" and done.title == "SceneNet: A Small Paper"
    figure = (await store.find_blocks(ME, paper.id, ("fig-1",)))[0]
    assert figure.media_id
    assert (await store.media(ME, paper.id, figure.media_id)).data[:4] == b"RIFF"
    filed, _ = await papers.add(ME, entry_id=UUID(int=9))
    await papers.parse(ME, filed.id)
    assert (await store.get(ME, filed.id)).parse_status == "ready"


async def test_failures_are_fixed_codes_and_can_be_retried() -> None:
    store = InMemoryPaperStore()
    papers = service(store, FetchFailed("fetch_not_found"))
    paper, _ = await papers.add(ME, link="2004.03967")
    await papers.parse(ME, paper.id)
    failed = await store.get(ME, paper.id)
    assert (failed.parse_status, failed.parse_error) == ("failed", "fetch_not_found")
    assert failed.parse_stage == "fetch"

    async def broken(_files: Fetched, _report: Report) -> Output:
        await _report("structure", 0.5)
        return Output({"error": "Traceback: secret path"}, {})

    papers = service(store, engine=broken)
    await store.requeue(ME, paper.id, NOW, uuid4())
    with pytest.raises(PaperConflict):
        await store.requeue(ME, paper.id, NOW, uuid4())
    await store.requeue(ME, paper.id, NOW + timedelta(minutes=16), uuid4())
    await papers.parse(ME, paper.id)
    failed = await store.get(ME, paper.id)
    assert failed.parse_error == "internal"
    assert failed.parse_stage == "structure"


async def ready() -> tuple[Papers, InMemoryPaperStore, UUID]:
    store = InMemoryPaperStore()
    papers = service(store)
    paper, _ = await papers.add(ME, link="2004.03967")
    await papers.parse(ME, paper.id)
    return papers, store, paper.id


async def test_a_bot_key_point_must_quote_the_paper_and_stays_a_proposal() -> None:
    papers, store, paper = await ready()
    bot: JsonObject = {"kind": "bot", "id": "b"}
    good: JsonObject = {
        "anchor": "s-2-1-p1",
        "category": "method",
        "quote": r"We minimise $\mathbf{x}^2$ directly.",
        "summary": "直接最小化",
    }
    done, refused = await papers.propose(
        ME,
        paper,
        [
            good,
            {**good, "quote": "invented"},
            {**good, "anchor": "s-9"},
            {**good, "category": "rating", "quote": "We"},
        ],
        bot,
    )
    assert done == 1 and len(refused) == 3
    assert [m.status for m in await store.marks(ME, paper)] == ["proposed"]
    assert (await papers.propose(ME, paper, [good], bot))[0] == 0
    with pytest.raises(PaperNotFound):
        await papers.propose(THEM, paper, [good], bot)


async def test_a_translation_may_not_lose_a_formula() -> None:
    papers, store, paper = await ready()
    before = await papers.untranslated(ME, paper, "zh", 50)
    done, refused = await papers.translate(
        ME, paper, "zh", {"s-2-1-p1": "直接最小化。", "s-1-p1": "引言", "nope": "x"}, "Bot"
    )
    assert done == 1 and len(refused) == 2
    assert len(await papers.untranslated(ME, paper, "zh", 50)) == len(before) - 1
    assert await store.translations(ME, paper, "zh", ("s-1-p1",)) == {"s-1-p1": "引言"}
    with pytest.raises(InvalidPaper):
        await papers.translate(ME, paper, "xx", {"s-1-p1": "x"}, "Bot")


async def test_a_question_carries_only_text_the_paper_contains() -> None:
    _, store, paper = await ready()
    chosen = await select(store, ME, paper, "s-1-p1", 0, 8, "Sentence")
    message, brief = question_text(chosen, "什么意思？")
    assert "Sentence" in message and str(paper) in brief
    for args in (("s-1-p1", 0, 8, "invented"), ("s-1-p1", 5, None, ""), ("zz", None, None, "")):
        with pytest.raises(InvalidPaper):
            await select(store, ME, paper, *args)
    assert (await select(store, ME, paper, "eq-1", None, None, "")).quote


def test_arxiv_links_are_recognised() -> None:
    for text in ("2004.03967", "arXiv:2004.03967v1", "https://arxiv.org/pdf/2004.03967.pdf"):
        assert arxiv_id(text) == "2004.03967"
    assert arxiv_id("https://arxiv.org.evil.test/abs/2004.03967") is None


async def test_the_arxiv_client_never_leaves_arxiv() -> None:
    asked: list[str] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        asked.append(str(request.url))
        if "e-print" in request.url.path:
            return httpx2.Response(302, headers={"location": "https://arxiv.org/src/2004.03967"})
        if request.url.path.startswith("/src"):
            return httpx2.Response(200, content=SOURCE)
        return httpx2.Response(302, headers={"location": "http://169.254.169.254/latest"})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(answer)) as client:
        with pytest.raises(FetchFailed, match="fetch_unavailable"):
            await fetch_arxiv("2004.03967", client=client, pause=0)
    assert {httpx2.URL(url).host for url in asked} <= {"arxiv.org", "export.arxiv.org"}

    def missing(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(404)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(missing)) as client:
        with pytest.raises(FetchFailed, match="fetch_not_found"):
            await fetch_arxiv("2004.03967", client=client, pause=0)


async def test_a_stuck_engine_is_killed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("mantle.research.papers.DEADLINE", 0.01)
    async with asyncio.timeout(20):
        with pytest.raises(Unreadable, match="timeout"):
            await run_engine(Fetched(SOURCE, None), quiet)


async def _ready(world_blocks: list[Block]) -> tuple[Papers, InMemoryPaperStore, UUID]:
    store = InMemoryPaperStore()
    paper = await store.add(ME, Paper(id=uuid4(), title="T", arxiv_id="2101.00001"), NOW)
    await store.finish(
        ME, paper.id, Parsed(blocks=tuple(world_blocks), parser="latex"), NOW, attempts=()
    )
    return Papers(store, uuid4, lambda: NOW), store, paper.id


_BOT: JsonObject = {"bot": "Reader", "bot_id": str(uuid4())}
_TEXTS = [
    Block(seq=i, kind="para", anchor=f"s-1-p{i + 1}", text=text, source="latex")
    for i, text in enumerate(
        ("We train $f_\\theta$ on graphs.", "Accuracy drops with depth [3].", "It is slow.")
    )
]


async def test_a_bot_translates_and_bad_paragraphs_are_not_saved() -> None:
    service, store, key = await _ready(_TEXTS)
    asked: list[str] = []

    async def model(_ctx: TenantContext, prompt: str, data: str) -> str:
        assert "$f_" not in prompt  # Paper text only travels as material.
        rows = json.loads(data)["material"]
        asked.extend(r["anchor"] for r in rows)
        items = [
            {"anchor": "s-1-p1", "text": "我们训练模型。"},  # Lost its formula.
            {"anchor": "s-1-p2", "text": "准确率随深度下降 [3]。"},
            {"anchor": "s-9-p9", "text": "不在这批里"},
        ]
        return "```json\n" + json.dumps({"items": items}) + "\n```"

    paper = await service.begin(ME, key, "translate", _BOT)
    assert paper.assist["translate"]["status"] == "running"
    assert store.jobs[-1][1] == "paper.assist"
    with pytest.raises(PaperConflict):
        await service.begin(ME, key, "translate", _BOT)
    await service.assist(ME, key, "translate", model)
    assert asked == ["s-1-p1", "s-1-p2", "s-1-p3", "s-1-p1", "s-1-p3"]  # One retry.
    assert await store.translated(ME, key, "zh") == (1, 3)
    state = (await store.get(ME, key)).assist["translate"]
    assert isinstance(state, dict)
    assert (state["status"], state["done"], state["total"]) == ("done", 1, 3)
    await service.assist(ME, key, "translate", model)  # A job delivered twice does nothing.
    assert len(asked) == 5


async def test_translation_runs_ahead_of_the_reader() -> None:
    many = [
        Block(seq=i, kind="para", anchor=f"s-1-p{i + 1}", text=f"Sentence {i + 1}.", source="latex")
        for i in range(60)
    ]
    service, store, key = await _ready(many)

    async def model(_ctx: TenantContext, _prompt: str, data: str) -> str:
        rows = json.loads(data)["material"]
        return json.dumps({"items": [{"anchor": r["anchor"], "text": "译文"} for r in rows]})

    async def run(anchor: str | None = None, whole: bool = False) -> set[str]:
        before = await store.translations(ME, key, "zh", tuple(b.anchor for b in many))
        await service.begin(ME, key, "translate", _BOT, anchor=anchor, whole=whole)
        await service.assist(ME, key, "translate", model)
        after = await store.translations(ME, key, "zh", tuple(b.anchor for b in many))
        return set(after) - set(before)

    assert await run() == {f"s-1-p{n}" for n in range(1, 25)}
    assert await run(anchor="s-1-p11") == {f"s-1-p{n}" for n in range(25, 35)}
    with pytest.raises(PaperConflict):  # The next part is there already.
        await service.begin(ME, key, "translate", _BOT, anchor="s-1-p5")
    assert len(await run(whole=True)) == 26


async def test_a_parsed_paper_is_prepared_once() -> None:
    service, store, key = await _ready(_TEXTS)
    count = len(store.jobs)
    await service.prepare(ME, key)
    assert [job[1] for job in store.jobs[count:]] == ["paper.assist"] * 2
    paper = await store.get(ME, key)
    assert {task: paper.assist[task]["status"] for task in paper.assist} == {  # type: ignore[index,call-overload]
        "keys": "running",
        "translate": "running",
    }
    await service.prepare(ME, key)
    assert len(store.jobs) == count + 2


async def test_a_bot_proposes_only_verbatim_key_points() -> None:
    service, store, key = await _ready(_TEXTS)

    async def model(_ctx: TenantContext, _prompt: str, _data: str) -> str:
        good = {"anchor": "s-1-p3", "quote": "It is slow.", "category": "limitation"}
        return json.dumps(
            {"items": [{**good, "summary": "速度慢"}, {**good, "quote": "It is fast."}, 7]}
        )

    await service.begin(ME, key, "keys", _BOT)
    await service.assist(ME, key, "keys", model)
    (mark,) = await store.marks(ME, key)
    assert (mark.status, mark.quote, mark.created_by["name"]) == (
        "proposed",
        "It is slow.",
        "Reader",
    )


@pytest.mark.parametrize("answer", ["not json", '{"items": 3}', '{"items": []}'])
async def test_useless_answers_and_failures_are_reported(answer: str) -> None:
    service, store, key = await _ready(_TEXTS)

    async def useless(_ctx: TenantContext, _prompt: str, _data: str) -> str:
        return answer

    async def broken(_ctx: TenantContext, _prompt: str, _data: str) -> str:
        raise AssistFailed("usage_limit")

    for model, code in ((useless, "nothing_usable"), (broken, "usage_limit")):
        for task in ("keys", "translate"):
            await service.begin(ME, key, task, _BOT)
            await service.assist(ME, key, task, model)
            state = (await store.get(ME, key)).assist[task]
            assert isinstance(state, dict)
            assert (state["status"], state["error"]) == ("failed", code)
    assert await store.marks(ME, key) == []


# Damaged and unusual files -------------------------------------------------------

# "~" is one mathematical italic o (two UTF-16 halves), "^" is a half on its own.
CMAP = b"""/CIDInit /ProcSet findresource begin 12 dict begin begincmap
/CMapName /T def /CMapType 2 def
1 begincodespacerange <00> <FF> endcodespacerange
2 beginbfchar <7E> <D835DC5C> <5E> <D835> endbfchar
1 beginbfrange <20> <5D> <0020> endbfrange
1 beginbfrange <5F> <7D> <005F> endbfrange
endcmap end end"""


def _odd_pdf() -> bytes:
    return pdf(
        [
            [
                (150, 760, 18, "A Paper With Odd Letters"),
                (72, 720, 14, "1 Introduction"),
                *prose(700, "First"),
                (72, 440, 10, "Here ~ stands for an object and ^ is half a letter in this file."),
            ],
            [
                (72, 720, 14, "2 Method"),
                *prose(700, "Second"),
                (72, 440, 14, "3 Results"),
                *prose(420, "Third"),
            ],
        ],
        CMAP,
    )


def test_text_is_made_storable() -> None:
    assert clean("a \ud835\udc5c b") == "a \U0001d45c b"
    assert clean("a \ud835 b \udc5c") == "a \ufffd b \ufffd"
    assert clean({"k\x00": ["x\x0cy", ("z\x02",), 1.5, None]}) == {"k": ["x y", ["z"], 1.5, None]}
    assert clean("plain\n\t中文 𝑜") == "plain\n\t中文 𝑜"


async def test_letters_beyond_the_basic_plane_do_not_break_a_pdf() -> None:
    out = await run_engine(Fetched(None, _odd_pdf()), quiet)
    assert out.data.get("error") is None
    text = json.dumps(out.data["items"], ensure_ascii=False)
    text.encode()  # No half is left.
    assert "Here $o$ stands for an object and \ufffd is half a letter" in text


def test_one_damaged_page_does_not_cost_the_paper(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    real, calls = read_pdf.__globals__["_lines"], 0

    def lines(page: int, *rest: object) -> object:
        nonlocal calls
        calls += 1
        if page in broken:
            raise OverflowError("private text")
        return real(page, *rest)

    monkeypatch.setattr("mantle.research.paper_pdf._lines", lines)
    page = [
        (150, 765, 18, "A Paper With a Bad Page"),
        (72, 740, 14, "1 Introduction"),
        *prose(720, "First"),
        (72, 480, 14, "2 Method"),
        *prose(460, "Second"),
        (72, 220, 14, "3 Results"),
        *prose(200, "Third")[:10],
    ]
    (tmp_path / "pdf").write_bytes(pdf([page, [(72, 720, 10, "Lost")]]))
    broken = {2}
    out = run(tmp_path)
    assert out["attempts"] == [{"route": "pdf_layout", "result": "ok", "skipped_pages": [2]}]
    assert out["page_count"] == 2
    broken = {1, 2}
    assert run(tmp_path)["error"] == "pdf_invalid"
    assert calls == 4


def test_a_figure_that_cannot_be_drawn_is_only_a_missing_figure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def fail(*_args: object) -> None:
        raise OverflowError

    monkeypatch.setattr("mantle.research.paper_worker._sheet", fail)
    (tmp_path / "source").write_bytes(SOURCE)
    out = run(tmp_path)
    assert out["parser"] == "latex" and out["images"] == {}


def test_a_broken_reader_falls_back_and_says_where_but_not_what(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def fail(*_args: object) -> None:
        raise AttributeError("private text")

    monkeypatch.setattr("mantle.research.paper_worker.read_latex", fail)
    (tmp_path / "source").write_bytes(SOURCE)
    (tmp_path / "pdf").write_bytes(PDF)
    out = run(tmp_path)
    assert out["parser"] == "pdf_layout"
    assert "private" not in str(out["faults"]) and "AttributeError" in str(out["faults"])


def test_repeated_section_numbers_never_share_an_anchor() -> None:
    items = [Raw("heading", "A", number=n) for n in ("1", "1.b", "1", "1.b", "1")]
    anchors = [b.anchor for b in build(RawPaper("latex", items=items))]
    assert anchors[:2] == ["s-1", "s-1-b"] and len(set(anchors)) == 5


async def test_a_crash_and_a_refused_result_are_failures_not_endless_parsing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def engine(_files: Fetched, _report: Report) -> Output:
        return Output({"error": "internal", "faults": ["KeyError paper_pdf.py:7", "a\nb"]}, {})

    store = InMemoryPaperStore()
    papers = service(store, engine=engine)
    paper, _ = await papers.add(ME, link="2004.03967")
    await papers.parse(ME, paper.id)
    assert "KeyError paper_pdf.py:7" in caplog.text and "a\nb" not in caplog.text

    async def refuse(*_args: object, **_kwargs: object) -> Paper:
        raise InvalidPaper("blocks")

    monkeypatch.setattr(store, "finish", refuse)
    papers = service(store)
    await store.requeue(ME, paper.id, NOW + timedelta(minutes=16), uuid4())
    await papers.parse(ME, paper.id)
    failed = await store.get(ME, paper.id)
    assert (failed.parse_status, failed.parse_error) == ("failed", "internal")


async def test_a_translation_with_half_a_letter_is_stored_whole() -> None:
    papers, store, paper = await ready()
    block = next(
        b for b in await store.blocks(ME, paper, start=0, limit=99)
        if b.kind == "para" and "$" not in b.text
    )  # fmt: skip
    saved, _ = await papers.translate(ME, paper, "zh", {block.anchor: "译文 \ud835\x00"}, "bot")
    assert saved == 1
    kept = await store.translations(ME, paper, "zh", (block.anchor,))
    assert "译文 \ufffd" in str(kept[block.anchor])
