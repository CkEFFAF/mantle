"""Golden files for deterministic, citation-preserving R-09 exports."""

from copy import deepcopy
from pathlib import Path

import pytest

from mantle.core.protocol import JsonObject
from mantle.research.exports import export_table

FIXTURES = Path(__file__).parents[1] / "fixtures" / "research"
SPEC: JsonObject = {
    "rows": [
        {"kind": "variant", "label": "Ours, v2"},
        {"kind": "baseline", "label": "Base & Co."},
        {"kind": "run", "label": "A_1"},
    ],
    "metrics": [
        {"key": "recall", "label": "R@50 (%)", "goal": "max"},
        {"key": "loss", "label": "val_loss", "goal": "min"},
    ],
}
CELLS: tuple[JsonObject, ...] = tuple(
    {
        "row": i,
        "col": j,
        "metric": ("recall", "loss")[j],
        "value": v,
        "unfinished": i == 0,
        "source": {"kind": "run"} if i != 1 else "B-02",
        **({"citation": ("r-0451@40", "", "r-0450@50")[i]} if i != 1 else {}),
    }
    for i, row in enumerate(((50, 0.35), (49, None), (50, 0.25)))
    for j, v in enumerate(row)
)


@pytest.mark.parametrize(("fmt", "ext"), [("latex", "tex"), ("markdown", "md"), ("csv", "csv")])
def test_table_golden_files(fmt: str, ext: str) -> None:
    spec, cells = deepcopy((SPEC, CELLS))
    expected = (FIXTURES / f"comparison.{ext}").read_text(encoding="utf-8")
    assert export_table(spec, cells, fmt, {}) == expected
    assert export_table(spec, cells[::-1], fmt, {}) == expected
    assert (spec, cells) == (SPEC, CELLS)


def test_options_disable_citations_ranking_and_footnotes() -> None:
    complete = tuple({**cell, "unfinished": False} for cell in CELLS)
    options: JsonObject = {
        "bold_best": False,
        "underline_second": False,
        "sources": False,
        "decimals": 3,
    }
    text = export_table(SPEC, complete, "latex", options)
    assert "49.000" in text and "0.350" in text
    assert not any(
        k in text for k in ("r-0451", "B-02", "underline", "textbf", "dagger", "footnotesize")
    )
    md = export_table(SPEC, complete, "markdown", options)
    assert "†" not in md and "<u>" not in md and "**" not in md


def test_export_treats_labels_and_citations_as_data() -> None:
    spec: JsonObject = {
        "rows": [{"kind": "baseline", "label": " =1,2|<a>\n\\end{table}^^"}],
        "metrics": [{"key": "loss", "label": "@x"}],
    }
    cells: tuple[JsonObject, ...] = ({**CELLS[1], "col": 0, "citation": "B-02\n\\input{x}^^"},)
    tex = export_table(spec, cells, "latex", {})
    assert tex.count(r"\end{table}") == 1 and r"\input" not in tex and "^^" not in tex
    md = export_table(spec, cells, "markdown", {})
    assert r"\|&lt;a&gt;" in md and len(md.splitlines()) == 5
    csv = export_table(spec, cells, "csv", {})
    assert csv.startswith("method,'@x\n\"'=1,2") and len(csv.splitlines()) == 2


@pytest.mark.parametrize(
    "options",
    [
        {"decimals": -1},
        {"decimals": 9},
        {"decimals": True},
        {"sources": 1},
        {"other": False},
    ],
)
def test_invalid_options(options: JsonObject) -> None:
    with pytest.raises(ValueError, match="Invalid table export"):
        export_table(SPEC, CELLS, "latex", options)


def test_corrupt_cells_never_produce_silent_results() -> None:
    for bad in (
        CELLS[1:],
        (CELLS[1], *CELLS[1:]),
        ({**CELLS[0], "metric": "loss"}, *CELLS[1:]),
        ({**CELLS[0], "value": float("nan")}, *CELLS[1:]),
    ):
        with pytest.raises(ValueError):
            export_table(SPEC, bad, "latex", {})
    with pytest.raises(ValueError):
        export_table(SPEC, CELLS, "html", {})
