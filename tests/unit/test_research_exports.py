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


def test_headings_over_groups_of_columns_as_in_a_paper() -> None:
    spec: JsonObject = {
        "rows": [
            {"kind": "run", "label": "Ours", "ours": True},
            {"kind": "baseline", "label": "Base & Co."},
        ],
        "metrics": [
            {"key": "a", "label": "mA@3", "group": ["Predicate", "Head"]},
            {"key": "b", "label": "mA@5", "group": ["Predicate", "Head"]},
            {"key": "c", "label": "mA@3", "group": ["Predicate", "Tail"]},
            {"key": "d", "label": "A@50", "group": ["Triplet", "Tail"]},
        ],
    }
    cells = tuple(
        {"row": i, "col": j, "metric": k, "value": v + j, "unfinished": False, "source": "x"}
        for i, v in enumerate((9.0, 5.0))
        for j, k in enumerate("abcd")
    )
    text = export_table(spec, cells, "latex", {"sources": False, "underline_second": False})
    assert text.splitlines()[5:] == [
        r"\toprule",
        r"\multirow{3}{*}{Method} & \multicolumn{3}{c}{Predicate} & \multicolumn{1}{c}{Triplet} \\",
        r"\cmidrule(lr){2-4} \cmidrule(lr){5-5}",
        r" & \multicolumn{2}{c}{Head} & \multicolumn{1}{c}{Tail} & \multicolumn{1}{c}{Tail} \\",
        r"\cmidrule(lr){2-3} \cmidrule(lr){4-4} \cmidrule(lr){5-5}",
        r" & mA@3 & mA@5 & mA@3 & A@50 \\",
        r"\midrule",
        r"Base \& Co. & 5.00 & 6.00 & 7.00 & 8.00 \\",
        r"\rowcolor{gray!12}",
        r"\textbf{Ours} & \textbf{9.00} & \textbf{10.00} & \textbf{11.00} & \textbf{12.00} \\",
        r"\bottomrule",
        r"\end{tabular}",
        r"\end{table}",
    ]
    assert "\\toprule" not in export_table(spec, cells, "csv", {})
    head = export_table(spec, cells, "csv", {}).splitlines()[0]
    assert (
        head
        == "method,Predicate Head mA@3,Predicate Head mA@5,Predicate Tail mA@3,Triplet Tail A@50"
    )
    assert export_table(spec, cells, "markdown", {}).splitlines()[-1].startswith("| Ours |")


def test_headings_are_data_too() -> None:
    spec: JsonObject = {
        "rows": [{"kind": "run", "label": "x"}],
        "metrics": [
            {"key": "a", "label": "l", "group": [r"\input{secret}"]},
            {"key": "b", "label": "l"},
        ],
    }
    cells = tuple(
        {"row": 0, "col": j, "metric": k, "value": 1.0, "unfinished": True, "source": "x"}
        for j, k in enumerate("ab")
    )
    text = export_table(spec, cells, "latex", {})
    assert r"\input" not in text
    assert r"\cmidrule(lr){2-2}" in text and "{3-3}" not in text
