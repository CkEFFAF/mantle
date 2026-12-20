"""Render only public snapshot fields. No JavaScript, account state, links or network fetches."""

from datetime import datetime
from html import escape
from typing import Any

from mantle.core.protocol import JsonObject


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


def public_page(manifest: JsonObject, published_at: datetime) -> str:
    book: Any = manifest
    title = escape(book["title"])
    parts = [
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f"<title>{title} · Mantle</title>",
        "<style>body{color:#1f2c4b;font:17px/1.82 system-ui;max-width:44rem;margin:auto;"
        "padding:2rem 5vw;overflow-wrap:anywhere}h2{border-top:1px solid #d6e1fa;padding-top:1em}"
        "small{color:#58678d}h1,h2,h3{line-height:1.4}</style><main>",
        f"<small>Mantle · {published_at.date().isoformat()}</small><h1>{title}</h1>",
        "<p>" + escape(book["desc"]) + "</p>",
    ]
    for chapter in book["chapters"]:
        parts.append("<h2>" + escape(chapter["title"]) + "</h2>")
        for section in chapter["sections"]:
            parts.append("<h3>" + escape(section["title"]) + "</h3>")
            parts.extend(_block(b) for b in section["blocks"])
    return "".join(parts) + "</main></html>"
