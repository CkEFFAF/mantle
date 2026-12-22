"""Formulas of a PDF: variables in the text, and displayed ones read by a service (0013 §4.4)."""

import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx2
import pytest

from mantle.core.tenancy import TenantContext
from mantle.research.arxiv import Fetched
from mantle.research.formulas import (
    Formula,
    KeyRejected,
    read_formulas,
    simpletex,
    tidy,
    valid_token,
)
from mantle.research.paper_inline import Glyph, mark, stored
from mantle.research.papers import Output, Papers, Report, SourceFile
from mantle.substrate.papers_fakes import InMemoryPaperStore

NOW = datetime(2026, 12, 22, tzinfo=UTC)
ME = TenantContext(UUID(int=1))
KEY = "synthetic-formula-key"
WORDS = "The method is explained here in ordinary words that go on for a while. " * 12


def line(*runs: tuple[str, str, float, float]) -> list[Glyph]:
    """Letters side by side from (text, font, size, baseline)."""
    out, x = [], 0.0
    for text, font, size, base in runs:
        for c in text:
            wide = size * 0.5
            if c != " ":
                out.append(Glyph(c, x, x + wide, base, size, font))
            x += wide
    return out


@pytest.mark.parametrize(
    ("runs", "expected"),
    [
        (
            (("where ", "Times", 10, 0), ("g", "CMMI10", 10, 0), ("i", "CMMI7", 7, 1.5),
             (" is", "Times", 10, 0)),
            "where $g_{i}$ is",
        ),
        (
            (("the ", "Times", 10, 0), ("x", "CMMI10", 10, 0), ("2", "CMR7", 7, -4),
             (" term", "Times", 10, 0)),
            "the $x^{2}$ term",
        ),
        ((("plain words only", "Times", 10, 0),), "plain words only"),
    ],
)  # fmt: skip
def test_lowered_and_raised_letters_become_formulas(
    runs: tuple[tuple[str, str, float, float], ...], expected: str
) -> None:
    plain = "".join(r[0] for r in runs)
    assert stored(mark(line(*runs), plain)) == expected


def row(*glyphs: tuple[str, str, float, float, float]) -> list[Glyph]:
    """Letters at given places from (letter, font, size, baseline, left)."""
    return [
        Glyph(c, left, left + size * 0.5, base, size, font) for c, font, size, base, left in glyphs
    ]


BOLD, SMALL, SIGNS = "CMMIB10", "CMMI7", "MnSymbol10"


@pytest.mark.parametrize(
    ("glyphs", "expected"),
    [
        # A hat is a letter of its own on top of the variable, before or after it.
        (
            [("v", BOLD, 10, 0, 0), ("ˆ", "CMR10", 10, 0, 0.5), ("i", SMALL, 7, 1.5, 5)],
            r"$\hat{\boldsymbol{v}}_{i}$",
        ),
        ([("ˆ", "CMR10", 10, 0, 0.5), ("x", "CMMI10", 10, 0, 0)], r"$\hat{x}$"),
        # Limits stand over each other on a brace or a sum, which old fonts call "P".
        (
            [("y", "CMMI10", 10, 0, 0), ("}", SIGNS, 10, 0, 5), ("M", SMALL, 7, -4, 10),
             ("i", SMALL, 7, 2.5, 10)],
            r"$y\}_{i}^{M}$",
        ),
        (
            [("P", "CMEX10", 10, 0, 0), ("K", SMALL, 7, -4, 5), ("k", SMALL, 7, 2.5, 5),
             ("x", "CMMI10", 10, 0, 9)],
            r"$\sum_{k}^{K}x$",
        ),
        # More small letters than full ones: the full ones still set the line.
        (
            [("L", SIGNS, 10, 0, 0), ("n", SMALL, 7, 1.5, 5), ("o", SMALL, 7, 1.5, 8.5),
             ("d", SMALL, 7, 1.5, 12)],
            r"$\mathcal{L}_{nod}$",
        ),
        # A script with a script of its own.
        (
            [("x", "CMMI10", 10, 0, 0), ("s", SMALL, 7, 1.5, 5), ("t", "CMMI5", 5, 2.5, 8.5)],
            "$x_{s_{t}}$",
        ),
        ([("k", "CMSY10", 10, 0, 0), ("x", "CMMI10", 10, 0, 5), ("i", SMALL, 7, 1.5, 10)],
         "∥$x_{i}$"),
        (
            [("e", "CMMI10", 10, 0, 0), (".", "Times", 10, 0, 5), ("g", "CMMI10", 10, 0, 10),
             (".", "Times", 10, 0, 15)],
            "e.g.",
        ),
    ],
)  # fmt: skip
def test_signs_as_tex_prints_them(
    glyphs: list[tuple[str, str, float, float, float]], expected: str
) -> None:
    assert stored(mark(row(*glyphs), "".join(g[0] for g in glyphs))) == expected


def test_an_umlaut_of_a_name_is_no_variable() -> None:
    glyphs = row(("o", "Times", 10, 0, 0), ("¨", "Times", 10, 0, 0.2))
    assert mark(glyphs, "o¨") == "o¨"


def test_a_dollar_of_the_author_never_opens_a_formula() -> None:
    assert stored("It costs $5") == r"It costs \$5"


@pytest.mark.parametrize(
    ("latex", "number", "expected"),
    [
        (r"$$ x = y \tag{3} $$", "3", "x = y"),
        (r"a+b \quad (12)", "12", "a+b"),
        (r"f(2)", "3", "f(2)"),  # An argument is not the number beside the formula.
        (r"\href{https://example.test}{x}", None, None),
        (r"\frac{a}{b", None, None),
        ("x}{y", None, None),
        ("  ", None, None),
    ],
)
def test_tidy_keeps_only_what_can_be_shown(
    latex: str, number: str | None, expected: str | None
) -> None:
    assert tidy(latex, number) == expected


def test_a_key_has_a_plain_form() -> None:
    assert valid_token(KEY)
    assert not any(valid_token(x) for x in ("", "short", KEY + "\r\nHost: x", "a" * 201))


async def test_the_service_gets_only_the_picture_and_the_key() -> None:
    seen: list[httpx2.Request] = []
    replies = [
        httpx2.Response(200, json={"status": True, "res": {"latex": "x^2", "conf": 0.9}}),
        httpx2.Response(200, json={"status": False, "res": {}}),
        httpx2.Response(200, content=b"not json"),
        httpx2.Response(500),
        httpx2.Response(401),
        httpx2.Response(429),
    ]

    def answer(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return replies[len(seen) - 1]

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(answer)) as client:
        assert await simpletex(b"picture", KEY, client=client) == Formula("x^2", 0.9)
        for _ in range(3):
            assert await simpletex(b"picture", KEY, client=client) is None
        with pytest.raises(KeyRejected):
            await simpletex(b"picture", KEY, client=client)
        with pytest.raises(TimeoutError):
            await simpletex(b"picture", KEY, client=client)
    assert seen[0].url.host == "server.simpletex.cn" and seen[0].headers["token"] == KEY
    assert b"picture" in seen[0].content and KEY.encode() not in seen[0].content


async def test_a_busy_service_is_asked_again_and_doubtful_answers_are_left_out() -> None:
    tries: dict[bytes, int] = {}
    steps: list[tuple[int, int]] = []

    async def read(picture: bytes) -> Formula | None:
        tries[picture] = tries.get(picture, 0) + 1
        if picture == b"busy" and tries[picture] < 6:
            raise TimeoutError
        if picture == b"down":
            raise httpx2.ConnectError("no")
        return Formula("x", 0.2 if picture == b"doubt" else 0.9)

    async def done(n: int, total: int) -> None:
        steps.append((n, total))

    found = await read_formulas(
        {k: (k.encode(), None) for k in ("good", "busy", "doubt", "down")}, read, done, pause=0
    )
    assert set(found) == {"good", "busy"} and tries[b"down"] == 3
    assert steps[-1] == (4, 4)


async def parse(
    key: str | None, *, reject: bool = False, times: int = 1
) -> tuple[InMemoryPaperStore, UUID, list]:
    store, asked = InMemoryPaperStore(), []
    data = {
        "parser": "pdf_layout",
        "title": "A Paper",
        "images": {"0": {"width": 40, "height": 10}},
        "attempts": [{"route": "pdf_layout", "result": "ok"}],
        "items": [
            {
                "kind": "heading",
                "text": "Method",
                "level": 1,
                "number": "1",
                "page": 1,
                "bbox": None,
            },
            *({"kind": "para", "text": WORDS, "page": 1, "bbox": None} for _ in range(3)),
            {
                "kind": "equation",
                "text": "x 2",
                "number": "1",
                "image": "0",
                "page": 1,
                "bbox": None,
            },
        ],
    }

    async def engine(_files: Fetched, _report: Report) -> Output:
        return Output(json.loads(json.dumps(data)), {"0": b"RIFF0000WEBP"})

    async def load(_ctx: TenantContext, _entry: UUID, content: bool) -> SourceFile:
        return SourceFile("a.pdf", "a" * 64, 4, b"%PDF" if content else None)

    async def recognize(picture: bytes, given: str) -> Formula | None:
        asked.append((picture, given))
        if reject:
            raise KeyRejected
        return Formula(r"x^{2} \tag{1}", 0.93)

    papers = Papers(store, uuid4, lambda: NOW, load, engine=engine, recognize=recognize)
    await store.save_formula_key(ME, key, NOW)
    paper, _ = await papers.add(ME, entry_id=UUID(int=9))
    for _ in range(times):
        await papers.parse(ME, paper.id)
    return store, paper.id, asked


async def test_parsing_reads_formulas_with_the_owners_key() -> None:
    store, paper, asked = await parse(KEY)
    found = (await store.find_blocks(ME, paper, ("eq-1",)))[0]
    assert found.latex == "x^{2}" and found.media_id  # The picture stays, to compare with.
    assert asked == [(b"RIFF0000WEBP", KEY)]
    attempts = (await store.get(ME, paper)).parse_attempts
    assert {"route": "formulas", "result": "ok", "done": 1, "total": 1}.items() <= next(
        a for a in attempts if a["route"] == "formulas"
    ).items()


async def test_without_a_working_key_the_formula_stays_a_picture() -> None:
    store, paper, asked = await parse(None)
    assert asked == [] and (await store.find_blocks(ME, paper, ("eq-1",)))[0].latex is None
    store, paper, _ = await parse(KEY, reject=True)
    assert (await store.find_blocks(ME, paper, ("eq-1",)))[0].latex is None
    done = await store.get(ME, paper)
    assert done.parse_status == "ready"
    assert any(a.get("result") == "key_rejected" for a in done.parse_attempts)


async def test_parsing_again_does_not_send_the_same_picture() -> None:
    store, paper, asked = await parse(KEY, times=2)
    found = (await store.find_blocks(ME, paper, ("eq-1",)))[0]
    assert found.latex == "x^{2}" and found.confidence == 0.93 and len(asked) == 1
