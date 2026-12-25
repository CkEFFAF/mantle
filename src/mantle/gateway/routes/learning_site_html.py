"""Render only public snapshot fields. No JavaScript, account state or network fetches.

The live page is one document. The export is the same content as files that open without a server.
"""

import io
from base64 import b64encode
from datetime import UTC, datetime
from html import escape
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from mantle.core.protocol import JsonObject

_STYLE = (
    "body{color:#1f2c4b;font:17px/1.82 system-ui;max-width:44rem;margin:auto;"
    "padding:2rem 5vw;overflow-wrap:anywhere}h2{border-top:1px solid #d6e1fa;padding-top:1em}"
    "small{color:#58678d}h1,h2,h3{line-height:1.4}.pre{white-space:pre-wrap}"
    "pre,table{display:block;overflow-x:auto}pre{padding:1em;background:#f4f6fb;font-size:.85em}"
    "td,th{padding:.4em .8em;border:1px solid #d6e1fa;text-align:left}"
    ".fig{margin:1.5em 0;padding:1em;border:1px solid #ecd9b4;border-radius:14px;background:#fbefd8}"
    ".fig figcaption{font-weight:700}.fig input{margin:.6em .5em .6em 0;width:1.1em;height:1.1em}"
    ".fig img{display:block;width:100%;background:#fff;border-radius:10px}.fig p{margin:.6em 0 0}"
    ".fig input~div{display:none}"
    + ",".join(f".fig input:nth-of-type({i}):checked~div:nth-of-type({i})" for i in range(1, 13))
    + "{display:block}"
)
_LINK = {
    "pre": "前置",
    "cause": "因果",
    "part": "组成",
    "ana": "类比",
    "con": "对立",
    "ex": "举例",
}


def _figure(block: Any) -> str:
    """One picture per step, chosen with plain radio buttons.

    A picture inside ``img`` cannot run anything or reach the page around it.
    """
    group, steps = f"f{block['n']}", block["steps"]
    dots = "".join(
        f'<input type="radio" name="{group}" aria-label="第 {i} 步"{" checked" if i == 1 else ""}>'
        for i in range(1, len(steps) + 1)
    )
    shown = "".join(
        f'<div><img alt="" src="data:image/svg+xml;base64,{b64encode(s["svg"].encode()).decode()}">'
        f"<p>{f'<b>{i}/{len(steps)}</b> ' if len(steps) > 1 else ''}{escape(s['say'])}</p></div>"
        for i, s in enumerate(steps, 1)
    )
    title = escape(block["title"])
    return (
        f'<figure class="fig"><figcaption>{title}</figcaption>'
        f"{dots if len(steps) > 1 else ''}{shown}</figure>"
    )


def _block(block: Any) -> str:
    kind = block["t"]
    if kind == "p":
        return (
            "<p>"
            + "".join(
                escape(s["text"]) + ("<small>（示意数值）</small>" if s.get("note") else "")
                for s in block["s"]
            )
            + "</p>"
        )
    if kind in ("sum", "note", "ans30"):
        return "<p>" + escape(block["text"]) + "</p>"
    if kind == "fig":
        return _figure(block)
    if kind == "step":
        return "<h4>" + escape(block["text"]) + "</h4>"
    if kind == "table":
        head = "".join(f"<th>{escape(cell)}</th>" for cell in block["head"])
        rows = "".join(
            "<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in row) + "</tr>"
            for row in block["rows"]
        )
        title = f"<b>{escape(block['title'])}</b>" if block["title"] else ""
        return f"{title}<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>"
    if kind == "code":
        title = f"<b>{escape(block['title'])}</b>" if block["title"] else ""
        return f"{title}<pre>{escape(block['text'])}</pre>"
    if kind == "list":
        return "<ul>" + "".join(f"<li>{escape(i)}</li>" for i in block["items"]) + "</ul>"
    if kind == "flow":
        return (
            "<b>"
            + escape(block["title"])
            + "</b><ol>"
            + "".join(
                f"<li>{escape(head)} · {escape(detail)}</li>" for head, detail in block["steps"]
            )
            + "</ol>"
        )
    if kind == "cmp":
        text = "<b>" + escape(block["title"]) + "</b><p>" + escape(block["start"]) + "</p>"
        for side in (block["a"], block["b"]):
            text += "<b>" + escape(side["h"]) + "</b><ol>"
            text += "".join(f"<li>{escape(i)}</li>" for i in side["steps"])
            text += "</ol><p>" + escape(side["end"]) + "</p>"
        return text
    return ""


def _sections(chapter: Any) -> str:
    return "".join(
        "<h3>" + escape(section["title"]) + "</h3>" + "".join(_block(b) for b in section["blocks"])
        for section in chapter["sections"]
    )


def _notes(notes: Any) -> str:
    return "".join(
        "<h3>" + escape(n["title"]) + '</h3><p class="pre">' + escape(n["body"]) + "</p>"
        for n in notes
    )


def _map(graph: Any) -> str:
    """Every point once, with the confirmed links that start at it."""
    nodes = graph["nodes"]
    out: dict[int, list[str]] = {}
    for link in graph["links"]:
        out.setdefault(link["src"], []).append(
            "<li>" + _LINK[link["type"]] + " → " + escape(nodes[link["dst"]]["label"]) + "</li>"
        )
    parts = []
    for i, node in enumerate(nodes):
        sense = "：" + escape(node["sense"]) if node["sense"] else ""
        links = "<ul>" + "".join(out[i]) + "</ul>" if i in out else ""
        parts.append("<li><b>" + escape(node["label"]) + "</b>" + sense + links + "</li>")
    return "<ul>" + "".join(parts) + "</ul>"


def _document(title: str, head: str, body: str) -> str:
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{escape(title)} · Mantle</title>{head}<main>{body}</main></html>"
    )


def _heading(book: Any, published_at: datetime) -> str:
    return (
        f"<small>Mantle · {published_at.date().isoformat()}</small>"
        f"<h1>{escape(book['title'])}</h1><p>{escape(book['desc'])}</p>"
    )


def public_page(manifest: JsonObject, published_at: datetime) -> str:
    book: Any = manifest
    parts = [_heading(book, published_at)]
    for chapter in book["chapters"]:
        parts.append("<h2>" + escape(chapter["title"]) + "</h2>" + _sections(chapter))
    if book.get("notes"):
        parts.append("<h2>笔记</h2>" + _notes(book["notes"]))
    if book.get("map"):
        parts.append("<h2>知识网</h2>" + _map(book["map"]))
    return _document(book["title"], f"<style>{_STYLE}</style>", "".join(parts))


def static_site(manifest: JsonObject, exported_at: datetime) -> bytes:
    """A zip of plain pages. File names are ours, never text from the book."""
    book: Any = manifest
    head = (
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "style-src 'self'; img-src data:; base-uri 'none'; form-action 'none'\">"
        '<link rel="stylesheet" href="style.css">'
    )
    pages = [
        (f"chapter-{number:02d}.html", chapter["title"], _sections(chapter))
        for number, chapter in enumerate(book["chapters"], 1)
    ]
    if book.get("notes"):
        pages.append(("notes.html", "笔记", _notes(book["notes"])))
    if book.get("map"):
        pages.append(("map.html", "知识网", _map(book["map"])))
    contents = "".join(f'<li><a href="{name}">{escape(title)}</a></li>' for name, title, _ in pages)
    files = {
        "index.html": _document(
            book["title"], head, _heading(book, exported_at) + f"<ol>{contents}</ol>"
        ),
        "style.css": _STYLE,
    }
    for at, (name, title, body) in enumerate(pages):
        near = [("上一页", at - 1), ("下一页", at + 1)]
        links = ['<a href="index.html">目录</a>'] + [
            f'<a href="{pages[i][0]}">{label}</a>' for label, i in near if 0 <= i < len(pages)
        ]
        nav = "<p><small>" + " · ".join(links) + "</small></p>"
        files[name] = _document(title, head, f"{nav}<h1>{escape(title)}</h1>{body}{nav}")
    stamp = exported_at.astimezone(UTC)
    data = io.BytesIO()
    with ZipFile(data, "w") as archive:
        for name, text in files.items():
            info = ZipInfo(name, stamp.timetuple()[:6])
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, text)
    return data.getvalue()
