"""Turn a parser's raw pieces into stable, anchored paper blocks (m33 §4.1, 0013 §6.3–6.4).

Anchors depend only on the structure, never on the parser, so the same paper parsed from LaTeX
and from its PDF gets the same anchors wherever both recognise the same headings and numbers.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any
from uuid import UUID

from pydantic import JsonValue

from mantle.substrate.papers_protocol import MAX_BLOCK_TEXT, MAX_BLOCKS, Block, BlockKind, Parser

MIN_TEXT = 1200
_PREFIX = {"figure": "fig", "table": "tab", "equation": "eq", "reference": "ref"}


@dataclass(slots=True)
class Raw:
    kind: BlockKind
    text: str = ""
    level: int = 0
    number: str | None = None
    latex: str | None = None
    caption: str = ""
    cells: JsonValue = None
    image: str | None = None
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    confidence: float = 1


@dataclass(slots=True)
class RawPaper:
    parser: Parser
    title: str = ""
    authors: list[str] = field(default_factory=list)
    items: list[Raw] = field(default_factory=list)
    page_count: int | None = None


class Unreadable(ValueError):
    """The message is a stored error code, never text from the document."""


_CONTROL = re.compile("[\x00-\x08\x0e-\x1f\x7f\ufffe\uffff]")
_ODD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")


def clean(value: Any) -> Any:
    """Text that UTF-8 and PostgreSQL both accept, through lists and objects.

    PDFs, TeX files and models all produce halves of UTF-16 pairs and control characters. Two
    halves side by side become their character, a lone half becomes U+FFFD, controls go.
    """
    if isinstance(value, str):
        if not _ODD.search(value):
            return value
        joined = value.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
        return _CONTROL.sub("", re.sub("[\x0b\x0c]", " ", joined))
    if isinstance(value, dict):
        return {clean(k): clean(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [clean(v) for v in value]
    return value


def slug(number: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", number.lower()).strip("-")[:40]


def _suffix(n: int) -> str:
    text = ""
    while n:
        n, digit = divmod(n - 1, 26)
        text = chr(97 + digit) + text
    return text


def _pieces(text: str) -> list[str]:
    """Split a paragraph over the stored limit at a sentence end."""
    out = []
    while len(text) > MAX_BLOCK_TEXT:
        cut = text.rfind(". ", 1, MAX_BLOCK_TEXT - 1) + 1 or MAX_BLOCK_TEXT
        out.append(text[:cut].strip())
        text = text[cut:].strip()
    return [*out, text]


def build(paper: RawPaper, media: Mapping[str, UUID] | None = None) -> tuple[Block, ...]:
    """``media`` maps a raw image key to the stored image."""
    media = media or {}
    blocks: list[Block] = []
    used: dict[str, int] = {}
    taken: set[str] = set()
    counts: dict[str, int] = {}
    section, section_no, unnumbered = "s-0", "", 0

    def add(anchor: str, raw: Raw, text: str) -> None:
        base = anchor
        while True:  # "1" twice gives s-1-b, which a section numbered "1.b" may already have.
            used[base] = used.get(base, 0) + 1
            anchor = base if used[base] == 1 else f"{base}-{_suffix(used[base])}"
            if anchor not in taken:
                break
        taken.add(anchor)
        blocks.append(
            Block(
                seq=len(blocks),
                kind=raw.kind,
                anchor=anchor,
                text=text,
                section_no=section_no,
                level=raw.level,
                latex=raw.latex,
                page=raw.page,
                bbox=raw.bbox,
                media_id=media.get(raw.image or ""),
                number=raw.number,
                caption=raw.caption[:8000],
                cells=raw.cells,
                confidence=max(0.0, min(1.0, raw.confidence)),
                source=paper.parser,
            )
        )

    for item in paper.items:
        text = item.text.replace("\x00", "").strip()
        item.caption = item.caption.replace("\x00", "").strip()
        if item.kind in ("para", "footnote", "reference", "heading") and not text:
            continue
        if item.kind == "heading":
            if text.lower().rstrip(".") == "abstract":
                section, section_no = "s-abs", ""
            elif item.number and slug(item.number):
                section, section_no = "s-" + slug(item.number), item.number[:20]
            else:
                unnumbered += 1
                section, section_no = f"s-u{unnumbered}", ""
            counts[section] = 0
            add(section, item, text[:500])
        elif item.kind in _PREFIX:
            prefix = _PREFIX[item.kind]
            if item.latex is not None and len(item.latex) > MAX_BLOCK_TEXT:
                item = replace(item, latex=None, confidence=0.4)
            if item.number and slug(item.number):
                anchor = f"{prefix}-{slug(item.number)}"
            else:
                counts[prefix] = counts.get(prefix, 0) + 1
                anchor = f"{prefix}-u{counts[prefix]}"
            add(anchor, item, text[:MAX_BLOCK_TEXT])
        else:
            mark = {"para": "p", "footnote": "n", "caption": "c"}.get(item.kind, "x")
            for piece in _pieces(text):
                counts[section + mark] = counts.get(section + mark, 0) + 1
                add(f"{section}-{mark}{counts[section + mark]}", item, piece)
        if len(blocks) > MAX_BLOCKS:
            raise Unreadable("too_large")
    return tuple(blocks)


def check(blocks: tuple[Block, ...]) -> None:
    """Refuse a result that would show the reader rubbish; the caller falls back."""
    prose = [b.text for b in blocks if b.kind == "para"]
    text = "".join(prose)
    if len(prose) < 3 or len(text) < MIN_TEXT:
        raise Unreadable("no_text")
    if not any(b.kind == "heading" for b in blocks):
        raise Unreadable("no_structure")
    odd = sum(c == "�" or "\ue000" <= c <= "\uf8ff" for c in text)
    if odd > len(text) * 0.05:
        raise Unreadable("garbled")
