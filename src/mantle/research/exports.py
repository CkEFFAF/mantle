"""Deterministic comparison tables from resolved snapshot cells (m32 §4.12)."""

import csv
import html
import io
import re
from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, ValidationError

from mantle.core.protocol import JsonObject


class _Input(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True, allow_inf_nan=False)


class _Options(_Input, extra="forbid"):
    bold_best: bool = True
    underline_second: bool = True
    decimals: int = Field(default=2, ge=0, le=8)
    sources: bool = True


class _Row(_Input):
    kind: Literal["baseline", "variant", "run"]
    label: str


class _Metric(_Input):
    key: str
    label: str
    goal: Literal["min", "max"] = "max"


class _Spec(_Input):
    rows: list[_Row] = Field(min_length=1)
    metrics: list[_Metric] = Field(min_length=1)


class _Cell(_Input):
    row: int = Field(ge=0)
    col: int = Field(ge=0)
    metric: str
    value: float | None
    citation: str | None = Field(validation_alias=AliasChoices("citation", "source"))
    unfinished: bool


_TEX = str.maketrans(
    {
        **{c: "\\" + c for c in "#$%&_{}"},
        "\\": r"\textbackslash{}",
        "^": r"\textasciicircum{}",
        "~": r"\textasciitilde{}",
        "<": r"\textless{}",
        ">": r"\textgreater{}",
    }
)


def _label(label: str, fmt: str) -> str:
    text = " ".join(label.split())
    if fmt == "latex":
        return text.translate(_TEX)
    if fmt == "markdown":
        return re.sub(r"([\\|*_\x60\[\]~])", r"\\\1", html.escape(text, quote=False))
    # Keep method and metric labels literal even when opened in a spreadsheet.
    return "'" + text if text.startswith(("=", "+", "-", "@")) else text


def _value(cell: _Cell, order: list[float], fmt: str, opts: _Options) -> str:
    if cell.value is None:
        return {"csv": "", "latex": "---", "markdown": "—"}[fmt]
    text = f"{cell.value:.{opts.decimals}f}"
    if fmt == "csv":
        return text
    if opts.bold_best and cell.value == order[0]:
        text = rf"\textbf{{{text}}}" if fmt == "latex" else f"**{text}**"
    elif opts.underline_second and len(order) > 1 and cell.value == order[1]:
        text = rf"\underline{{{text}}}" if fmt == "latex" else f"<u>{text}</u>"
    if fmt == "latex" and opts.sources and cell.citation:
        # Comments must end before the next '&' or '\\'. Strip TeX's ^^ escapes, too.
        source = _label(cell.citation, "latex")
        text += f" % {source}\n"
    return text


def _latex(header: list[str], rows: list[list[str]], bases: int, unfinished: bool) -> str:
    out = [
        r"\begin{table}[t]",
        r"\centering",
        r"\begin{tabular}{l" + "c" * (len(header) - 1) + "}",
        r"\toprule",
        " & ".join(header) + r" \\",
        r"\midrule",
    ]
    for i, row in enumerate(rows):
        if i and i == bases:
            out.append(r"\midrule")
        out.append(" & ".join(row) + r" \\")
    out.extend([r"\bottomrule", r"\end{tabular}"])
    if unfinished:
        out.append(r"\\[2pt]{\footnotesize $^\dagger$ Run incomplete; final numbers pending.}")
    return "\n".join([*out, r"\end{table}"]) + "\n"


def _markdown(header: list[str], rows: list[list[str]], unfinished: bool) -> str:
    out = ["| " + " | ".join(header) + " |", "|---|" + "---:|" * (len(header) - 1)]
    out.extend("| " + " | ".join(row) + " |" for row in rows)
    if unfinished:
        out.extend(["", "† 运行尚未完成，最终数值待更新。"])
    return "\n".join(out) + "\n"


def export_table(
    spec: JsonObject, cells: tuple[JsonObject, ...], format: str, options: JsonObject
) -> str:
    """Render only server-resolved values. Rank distinct unrounded observations per metric."""
    if format not in ("markdown", "latex", "csv"):
        raise ValueError("Invalid export format")
    try:
        table = _Spec.model_validate(spec)
        opts = _Options.model_validate(options)
        data = [_Cell.model_validate(cell) for cell in cells]
    except ValidationError:
        raise ValueError("Invalid table export") from None
    grid = {(c.row, c.col): c for c in data}
    if (
        len(grid) != len(data)
        or len(grid) != len(table.rows) * len(table.metrics)
        or any(
            c.row >= len(table.rows)
            or c.col >= len(table.metrics)
            or c.metric != table.metrics[c.col].key
            for c in data
        )
    ):
        raise ValueError("Inconsistent table cells")
    order = [
        sorted(
            {v for i in range(len(table.rows)) if (v := grid[i, j].value) is not None},
            reverse=metric.goal == "max",
        )
        for j, metric in enumerate(table.metrics)
    ]
    partial = {c.row for c in data if c.unfinished}
    header = [
        "method" if format == "csv" else "Method",
        *(_label(metric.label, format) for metric in table.metrics),
    ]
    indices = list(range(len(table.rows)))
    if format == "latex":
        indices.sort(key=lambda i: table.rows[i].kind != "baseline")
    rows = []
    for i in indices:
        name = _label(table.rows[i].label, format)
        if i in partial:
            name += r"$^\dagger$" if format == "latex" else "†"
        rows.append(
            [name, *(_value(grid[i, j], rank, format, opts) for j, rank in enumerate(order))]
        )
    if format == "latex":
        return _latex(header, rows, sum(r.kind == "baseline" for r in table.rows), bool(partial))
    if format == "markdown":
        return _markdown(header, rows, bool(partial))
    output = io.StringIO(newline="")
    csv.writer(output, lineterminator="\n").writerows([header, *rows])
    return output.getvalue()
