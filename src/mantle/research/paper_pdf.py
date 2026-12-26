"""Rebuild the structure of a born-digital PDF from its text layer (m33 §4.1, route pdf_layout).

No model runs here. Font size and weight, columns, gaps and numbering decide what is a heading, a
paragraph, a caption or a formula. Figures, tables and formulas are cut from the page as pictures,
because a picture of the original is always right. Runs only inside ``paper_worker``.
"""

import ctypes
import math
import re
import statistics
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

import pypdfium2 as pdfium  # type: ignore[import-untyped]
import pypdfium2.raw as raw  # type: ignore[import-untyped]

from .paper_blocks import Raw, RawPaper, Unreadable
from .paper_inline import Glyph, bare, mark, stored

MAX_PAGES = 300
SCALE = 2.4
type Box = tuple[float, float, float, float]  # left, top, right, bottom; the origin is top left

_NUMBERED = re.compile(r"^((?:\d{1,2}|[A-Z])(?:\.\d{1,2}){0,3})\.?\s+(\S.{0,150})$")
_NAMED = re.compile(
    r"^(abstract|references|bibliography|acknowledge?ments?|introduction|conclusions?|discussion"
    r"|related work|appendix|supplementary materials?|broader impact|limitations|methods?|results)"
    r"\.?$",
    re.I,
)
_CAPTION = re.compile(
    r"^(Figure|Fig\.?|Table|Tab\.)\s*([A-Z]?\.?\d{1,3}|[A-Z]\d{0,2})\s*[:.|]\s*", re.I
)
_EQ_NUMBER = re.compile(r"^(.*?)\s*\(((?:[A-Z]\.?)?\d{1,3}(?:\.\d{1,3})?[a-z]?)\)$", re.S)
_MATH_FONT = re.compile(r"CMMI|CMSY|CMEX|MSBM|MSAM|CMBSY|CMMIB|Math|EUFM|EUSM|RSFS|LMMath", re.I)
_BOLD = re.compile(r"bold|black|heavy|demi|CMBX|NimbusRomNo9L-Medi|-Medi|SFBX", re.I)
_ENDS = re.compile(r"[.!?:;。！？][\"”')\]\d,\s]*$")


@dataclass(slots=True)
class Line:
    page: int
    text: str
    box: Box
    size: float
    bold: bool
    math: float
    column: int = 0
    lead: float = 0  # The first letter's size: a superscript mark is not a section number.
    top: float = 0  # The largest letter: small capitals hide a heading's real size.
    rich: str = ""  # The text with its variables marked (paper_inline).

    @property
    def height(self) -> float:
        return self.box[3] - self.box[1]

    @property
    def width(self) -> float:
        return self.box[2] - self.box[0]


@dataclass(slots=True)
class _Char:
    c: str
    box: Box
    size: float
    font: int
    base: float


def _chars(page: pdfium.PdfPage, height: float, fonts: dict[str, int]) -> list[_Char]:
    text = page.get_textpage()
    handle, out = text.raw, []
    left, right, bottom, top = (ctypes.c_double() for _ in range(4))
    refs = [ctypes.byref(v) for v in (left, right, bottom, top)]
    buffer, flags = ctypes.create_string_buffer(256), ctypes.c_int()
    try:
        total = min(text.count_chars(), 60_000)
        high = 0  # The first half of a character beyond U+FFFF, such as a mathematical italic.
        for i in range(total):
            code = raw.FPDFText_GetUnicode(handle, i)
            if 0xD800 <= code < 0xDC00:
                after = raw.FPDFText_GetUnicode(handle, i + 1) if i + 1 < total else 0
                if 0xDC00 <= after < 0xE000:
                    high = code
                    continue  # Its second half carries the same position and font.
                code = 0xFFFD
            elif 0xDC00 <= code < 0xE000:
                code = 0x10000 + ((high - 0xD800) << 10) + (code - 0xDC00) if high else 0xFFFD
            elif code > 0x10FFFF:
                code = 0xFFFD
            high = 0
            if code in (0, 0xFFFE, 0xFFFF) or raw.FPDFText_IsGenerated(handle, i) == 1:
                continue
            angle = raw.FPDFText_GetCharAngle(handle, i)
            if 0.1 < angle < 6.18:
                continue  # The arXiv stamp, axis labels and watermarks.
            if not raw.FPDFText_GetCharBox(handle, i, *refs):
                continue
            # FPDFText_GetFontSize ignores the text matrix, so use the em box height.
            loose = raw.FS_RECTF()
            size = raw.FPDFText_GetFontSize(handle, i)
            if raw.FPDFText_GetLooseCharBox(handle, i, loose) and loose.top > loose.bottom:
                box = (loose.left, height - loose.top, loose.right, height - loose.bottom)
            else:
                box = (left.value, height - top.value, right.value, height - bottom.value)
            if not all(map(math.isfinite, (*box, size))):
                continue
            matrix = raw.FS_MATRIX()
            if raw.FPDFText_GetMatrix(handle, i, matrix) and matrix.d:
                size *= abs(matrix.d)
            length = raw.FPDFText_GetFontInfo(handle, i, buffer, 256, ctypes.byref(flags))
            name = buffer.raw[: max(0, length - 1)].decode("latin-1") if length else ""
            code = 0x2D if raw.FPDFText_IsHyphen(handle, i) == 1 else code
            across, up = ctypes.c_double(), ctypes.c_double()
            found = raw.FPDFText_GetCharOrigin(handle, i, ctypes.byref(across), ctypes.byref(up))
            base = height - up.value if found else box[3] - 0.2 * size
            font = fonts.setdefault(name, len(fonts))
            out.append(_Char(chr(code), box, round(size, 1), font, base))
    finally:
        text.close()
    return out


_LIGATURES = str.maketrans({"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st",
                            "\u00a0": " ", "\u2212": "−", "\u00ad": "-"})  # fmt: skip


def _lines(page: int, chars: list[_Char], fonts: list[str]) -> list[Line]:
    """Group characters into lines by baseline, then split a line at a gap as wide as a gutter."""
    solid = [c for c in chars if not c.c.isspace() and c.box[2] > c.box[0] - 0.01]
    if not solid:
        return []
    typical = Counter(c.size for c in solid).most_common(1)[0][0] or 10
    rows: list[list[_Char]] = []
    current: list[_Char] = []
    level: _Char | None = None  # The last letter of ordinary size.
    for c in chars:
        if not c.c.strip():
            continue
        if current:
            last = current[-1]
            middle = (c.box[1] + c.box[3]) / 2
            same = last.box[1] - 1 <= middle <= last.box[3] + 1 or (
                min(last.box[3], c.box[3]) - max(last.box[1], c.box[1])
                > 0.3 * min(last.box[3] - last.box[1], c.box[3] - c.box[1])
            )
            if not same and level is not None and max(c.size, last.size) <= level.size:
                # A subscript under a superscript misses it, but not the letter both belong to.
                same = level.box[1] - 1 <= middle <= level.box[3] + 1 and c.box[0] > level.box[0]
            gap = c.box[0] - last.box[2]
            if not same or gap > 1.6 * typical or gap < -3 * typical:
                rows.append(current)
                current, level = [], None
        current.append(c)
        if level is None or c.size >= 0.86 * level.size:
            level = c
    rows.append(current)
    out = []
    for row in rows:
        text, last_c = "", None
        for c in row:
            if last_c is not None and c.box[0] - last_c.box[2] > 0.13 * max(c.size, last_c.size, 5):
                text += " "
            text += c.c
            last_c = c
        text = text.translate(_LIGATURES).strip()
        if not text:
            continue
        size = Counter(c.size for c in row).most_common(1)[0][0]
        letters = [c for c in row if c.c.isalnum()] or row
        bold = sum(bool(_BOLD.search(fonts[c.font])) for c in letters) > 0.6 * len(letters)
        math = sum(bool(_MATH_FONT.search(fonts[c.font])) for c in row) / len(row)
        box = (min(c.box[0] for c in row), min(c.box[1] for c in row),
               max(c.box[2] for c in row), max(c.box[3] for c in row))  # fmt: skip
        out.append(
            Line(
                page,
                text,
                box,
                size,
                bold,
                math,
                top=max(c.size for c in letters),
                lead=row[0].size,
                rich=mark(
                    [Glyph(c.c, c.box[0], c.box[2], c.base, c.size, fonts[c.font]) for c in row],
                    text,
                )
                .translate(_LIGATURES)
                .strip(),
            )
        )
    return _join(out, typical)


def _join(lines: list[Line], typical: float) -> list[Line]:
    """Merge pieces of one visual line that the content stream drew separately."""
    out: list[Line] = []
    for line in lines:
        last = out[-1] if out else None
        if last is not None:
            overlap = min(last.box[3], line.box[3]) - max(last.box[1], line.box[1])
            gap = line.box[0] - last.box[2]
            if (
                overlap > 0.5 * min(last.height, line.height)
                and -2 * typical < gap < 1.6 * typical
                and line.box[2] > last.box[2]
            ):
                space = " " if gap > 0.17 * typical else ""
                total = len(last.text) + len(line.text)
                last.math = (last.math * len(last.text) + line.math * len(line.text)) / total
                if len(line.text) > len(last.text):
                    last.size, last.bold = line.size, line.bold
                last.text += space + line.text
                last.rich += space + line.rich
                last.top = max(last.top, line.top)
                last.box = (min(last.box[0], line.box[0]), min(last.box[1], line.box[1]),
                            max(last.box[2], line.box[2]), max(last.box[3], line.box[3]))  # fmt: skip
                continue
        out.append(line)
    return out


def _columns(lines: list[Line], width: float) -> bool:
    """Two columns when most of the long lines stop short of the middle on one side."""
    middle = width / 2
    long = [x for x in lines if x.width > width * 0.25]
    if len(long) < 12:
        return False
    sides = sum(x.box[2] < middle + 4 or x.box[0] > middle - 4 for x in long)
    left = sum(x.box[2] < middle + 4 for x in long)
    return sides > 0.7 * len(long) and 0.1 < left / len(long) < 0.95


def _order(lines: list[Line], width: float, two: bool) -> list[Line]:
    """Reading order: bands split by full-width lines, each band left column then right."""
    if not two:
        for x in lines:
            x.column = 0
        return sorted(lines, key=lambda x: (round(x.box[1], 0), x.box[0]))
    middle, out = width / 2, []
    band: list[Line] = []

    def close() -> None:
        out.extend(sorted((x for x in band if x.column == 1), key=lambda x: (x.box[1], x.box[0])))
        out.extend(sorted((x for x in band if x.column == 2), key=lambda x: (x.box[1], x.box[0])))
        band.clear()

    for x in sorted(lines, key=lambda x: (x.box[1], x.box[0])):
        full = x.box[0] < middle - 12 and x.box[2] > middle + 12
        if full:
            close()
            x.column = 0
            out.append(x)
        else:
            x.column = 1 if (x.box[0] + x.box[2]) / 2 < middle else 2
            band.append(x)
    close()
    return out


@dataclass(slots=True)
class _Page:
    number: int
    width: float
    height: float
    lines: list[Line]
    objects: list[Box]
    two: bool


def _objects(page: pdfium.PdfPage, height: float) -> list[Box]:
    found: list[Box] = []
    for item in page.get_objects(
        filter=(raw.FPDF_PAGEOBJ_IMAGE, raw.FPDF_PAGEOBJ_PATH, raw.FPDF_PAGEOBJ_SHADING),
        max_depth=6,
    ):
        try:
            left, bottom, right, top = item.get_bounds()
        except pdfium.PdfiumError:
            continue
        if not all(map(math.isfinite, (left, bottom, right, top))):
            continue
        found.append((left, height - top, right, height - bottom))
        if len(found) > 20_000:
            break
    return found


class _Reader:
    def __init__(self, data: bytes, progress: Callable[[int, int], None]) -> None:
        try:
            self.pdf = pdfium.PdfDocument(data)
            count = len(self.pdf)
        except pdfium.PdfiumError:
            raise Unreadable("pdf_invalid") from None
        if not 0 < count <= MAX_PAGES:
            raise Unreadable("too_large")
        self.count = count
        self.fonts: dict[str, int] = {}
        self.pages: list[_Page] = []
        self.images: dict[str, tuple[int, Box]] = {}
        self.skipped: list[int] = []
        for i in range(count):
            try:
                self.pages.append(self._page(i))
            except Exception:  # noqa: BLE001 - one damaged page does not cost the others.
                self.skipped.append(i + 1)
                self.pages.append(_Page(i + 1, 612, 792, [], [], False))
            progress(i + 1, count)
        if len(self.skipped) * 2 > count:
            raise Unreadable("pdf_invalid")
        if sum(len(x.text) for p in self.pages for x in p.lines) < 400:
            raise Unreadable("no_text")
        sizes: Counter[float] = Counter()
        for p in self.pages:
            for x in p.lines:
                sizes[x.size] += len(x.text)
        self.body = sizes.most_common(1)[0][0]
        self._drop_chrome()

    def _page(self, i: int) -> _Page:
        page = self.pdf[i]
        try:
            width, height = page.get_size()
            chars = _chars(page, height, self.fonts)
            lines = _lines(i + 1, chars, list(self.fonts))
            two = _columns(lines, width)
            ordered = _order(lines, width, two)
            return _Page(i + 1, width, height, ordered, _objects(page, height), two)
        finally:
            page.close()

    def _drop_chrome(self) -> None:
        """Headers, footers and page numbers: the same text, digits aside, near the same edge."""
        seen: Counter[str] = Counter()

        def key(p: _Page, x: Line) -> str | None:
            edge = "t" if x.box[3] < p.height * 0.09 else "b" if x.box[1] > p.height * 0.91 else ""
            return edge + re.sub(r"\d+", "#", x.text.lower()) if edge else None

        for p in self.pages:
            seen.update({k for x in p.lines if (k := key(p, x))})
        for p in self.pages:
            p.lines = [
                x
                for x in p.lines
                if not ((k := key(p, x)) and (seen[k] > 2 or re.fullmatch(r"[tb]#", k)))
                and not re.match(r"^arXiv:\d{4}\.\d+", x.text)
            ]

    def image(self, page: int, box: Box) -> str:
        key = f"p{len(self.images)}"
        self.images[key] = (page, box)
        return key

    # --- pieces ---

    def read(self) -> RawPaper:
        paper = RawPaper("pdf_layout", page_count=self.count)
        paper.title, skip = self._title()
        paper.authors = []
        items: list[Raw] = []
        references = started = False
        numbers: list[str] = []
        repeated = Counter(x.text for p in self.pages for x in p.lines)
        has_abstract = any(
            (h := self._heading(x, self.pages[0])) and h.text.lower() == "abstract"
            for x in self.pages[0].lines
        )
        for p in self.pages:
            lines = [x for x in p.lines if id(x) not in skip]
            pending: list[tuple[int, Raw]] = []
            taken = self._artifacts(p, lines, pending)
            pending.sort(key=lambda pair: pair[0])
            for n, line in enumerate(lines):
                while pending and pending[0][0] <= n:
                    items.append(pending.pop(0)[1])
                if id(line) in taken:
                    continue
                last = items[-1] if items else None
                if (
                    last is not None
                    and last.kind == "heading"
                    and last.page == line.page
                    and last.bbox is not None
                    and line.bold
                    and not _NUMBERED.match(line.text)
                    and not _NAMED.match(last.text)
                    and not _NAMED.match(line.text)
                    and abs(line.height - (last.bbox[3] - last.bbox[1])) < 2
                    and -1 <= line.box[1] - last.bbox[3] < 0.7 * line.height
                ):
                    last.text += " " + line.text.strip()  # A title over two lines.
                    last.bbox = line.box
                    continue
                heading = None if references and line.size <= self.body else self._heading(line, p)
                if heading is not None and (
                    (not started and has_abstract and heading.text.lower() != "abstract")
                    or not self._follows(heading.number, numbers)
                    or repeated[line.text] > 2
                ):
                    heading = None
                if heading is not None:
                    if heading.number:
                        numbers.append(heading.number)
                    if not started:
                        # Names and affiliations come before the first heading.
                        items = [x for x in items if x.kind in ("figure", "table")]
                        started = True
                    title = heading.text.lower().rstrip(".")
                    references = title in ("references", "bibliography")
                    items.append(heading)
                    continue
                self._prose(items, line, p, references)
            items.extend(x for _n, x in pending)
        for x in items:
            if x.kind in ("para", "reference"):
                x.text = re.sub(r"\s+", " ", x.text).strip()
            x.text, x.caption = stored(x.text), stored(x.caption)
        paper.items = [x for x in items if x.kind != "para" or re.search(r"\w{2}", x.text)]
        return paper

    @staticmethod
    def _follows(number: str | None, seen: list[str]) -> bool:
        """Whether a section number can come next. Keeps list items and tables out."""
        if number is None:
            return True
        if number in seen:
            return False
        top = number.split(".")[0]
        tops = [n.split(".")[0] for n in seen]
        if top in tops:
            return tops[-1] == top
        if top.isalpha():
            letters = [t for t in tops if t.isalpha()]
            return ord(top) <= (ord(letters[-1]) if letters else 64) + 2
        digits = [int(t) for t in tops if t.isdigit()]
        return int(top) <= (max(digits) if digits else 0) + 2 and int(top) > max(digits, default=-1)

    def _title(self) -> tuple[str, set[int]]:
        first = [x for x in self.pages[0].lines if x.box[1] < self.pages[0].height * 0.5]
        named = next((n for n, x in enumerate(first) if _NAMED.match(x.text)), len(first))
        head = [x for x in first[:named] if len(x.text) > 3]
        if not head:
            return "", set()
        size = max(x.size for x in head)
        parts = [x for x in head if x.size >= size - 0.3]
        if size < self.body * 1.1 or len(parts) > 5:
            return "", set()
        return " ".join(x.text for x in parts)[:500], {id(x) for x in parts}

    def _heading(self, line: Line, p: _Page) -> Raw | None:
        text = line.text.strip()
        capitals = text.isupper() and len(re.findall(r"[A-Z]", text)) > 4
        big = line.size > self.body * 1.08 or (capitals and line.top > self.body * 1.08)
        if len(text) > 160 or line.math > 0.5 or max(line.size, line.top) < self.body * 0.92:
            return None
        m = _NUMBERED.match(text)
        if (
            m
            and (line.bold or big or capitals)
            and line.lead > line.top * 0.75
            and re.search(r"[A-Za-z]{2}|[\u4e00-\u9fff]", m[2])
        ):
            number = m[1]
            if number.isdigit() and int(number) > 30:
                return None
            level = min(3, number.count(".") + 1)
            title = _untangle(m[2]) if capitals else m[2].strip()
            return Raw("heading", title, level, number, page=p.number, bbox=line.box)
        spaced = _untangle(text) if capitals else text
        named = _NAMED.match(spaced)
        if named and (line.bold or big or capitals):
            return Raw("heading", spaced.rstrip("."), 1, page=p.number, bbox=line.box)
        if (line.bold and big) and len(text) > 3 and not text.endswith((".", ",")):
            return Raw("heading", text, 2, page=p.number, bbox=line.box, confidence=0.7)
        return None

    def _prose(self, items: list[Raw], line: Line, p: _Page, references: bool) -> None:
        text = line.text
        small = line.size < self.body * 0.93 and not references
        if small and line.box[1] > p.height * 0.6 and re.match(r"^[\d*†‡§∗]+\s*\S", text):
            items.append(Raw("footnote", text, page=p.number, bbox=line.box))
            return
        last = items[-1] if items else None
        if last is not None and last.kind == "footnote" and small and last.page == p.number:
            self._append(last, line)
            return
        column = [x for x in p.lines if x.column == line.column and x.width > p.width * 0.2]
        left = statistics.median(x.box[0] for x in column) if column else line.box[0]
        right = max((x.box[2] for x in column), default=line.box[2])
        indented = line.box[0] - left > 6
        # A figure or footnote may interrupt a paragraph across columns and pages.
        open_para = next(
            (x for x in reversed(items[-6:]) if x.kind not in ("figure", "table", "footnote")), None
        )
        if references:
            fresh = bool(re.match(r"^\[[\w+.’'-]{1,12}\]|^\d{1,3}\.\s", text))
            styled = any(x.kind == "reference" and x.number for x in items)
            if not fresh and not styled:
                edge = min((x.box[0] for x in column), default=line.box[0])
                margin = [x.box[0] - edge < 3 for x in column]
                hanging = 0.1 < sum(margin) / max(1, len(margin)) < 0.8
                above = open_para.bbox if open_para is not None else None
                spaced = above is None or line.box[1] - above[3] > 0.25 * line.height
                fresh = line.box[0] - edge < 3 if hanging else spaced
            if fresh or open_para is None or open_para.kind != "reference":
                m = re.match(r"^\[?(\d{1,3})[\].]\s*", text)
                items.append(Raw("reference", text[m.end() :] if m else text,
                                 number=m[1] if m else None, page=p.number,
                                 bbox=line.box))  # fmt: skip
            else:
                self._append(open_para, line)
            return
        if open_para is None or open_para.kind != "para" or open_para.bbox is None:
            items.append(
                Raw("para", line.rich, page=p.number, bbox=line.box, confidence=self._trust(line))
            )
            return
        same_place = open_para.page == p.number and open_para.bbox[3] <= line.box[3] + 2
        gap = line.box[1] - open_para.bbox[3] if same_place else 0
        ended = bool(_ENDS.search(bare(open_para.text)))
        bullet = bool(re.match(r"^(?:[•◦▪–·]|\d{1,2}[.)]|\([a-z\d]\))\s", text))
        short = same_place and right - open_para.bbox[2] > 0  # replaced below
        short = self._last_right < right - 25
        new = (
            bullet
            or gap > 0.65 * line.height
            or (indented and ended and not self._last_indented)
            or (ended and short)
            or (line.bold and ended and not self._last_bold)
        )
        if new and not (not ended and not same_place and not bullet):
            items.append(
                Raw("para", line.rich, page=p.number, bbox=line.box, confidence=self._trust(line))
            )
        else:
            self._append(open_para, line)
        self._note(line, indented)

    _last_right = 1e9
    _last_indented = False
    _last_bold = False

    def _note(self, line: Line, indented: bool) -> None:
        self._last_right, self._last_indented = line.box[2], indented
        self._last_bold = line.bold

    @staticmethod
    def _trust(line: Line) -> float:
        # The text layer keeps formulas only as loose symbols.
        return 0.55 if line.math > 0.35 else 0.85

    @staticmethod
    def _append(item: Raw, line: Line) -> None:
        text = line.rich if item.kind == "para" else line.text
        if re.search(r"[a-z]-$", item.text) and text[:1].islower():
            item.text = item.text[:-1] + text
        else:
            item.text += " " + text
        if item.page == line.page and item.bbox is not None and line.box[1] >= item.bbox[1] - 2:
            item.bbox = _union(item.bbox, line.box)

    # --- figures, tables and formulas ---

    def _artifacts(self, p: _Page, lines: list[Line], out: list[tuple[int, Raw]]) -> set[int]:
        """Append (line index, piece) pairs to ``out``; return the lines those pieces cover."""
        taken: set[int] = set()
        for n, line in enumerate(lines):
            m = _CAPTION.match(line.text)
            if m is None or id(line) in taken:
                continue
            caption, last = [line], line
            for follow in lines[n + 1 :]:
                gap = follow.box[1] - last.box[3]
                if (
                    follow.column != line.column
                    or gap > 0.6 * line.height
                    or gap < -line.height
                    or abs(follow.size - line.size) > 0.6
                    or len(caption) > 25
                ):
                    break
                caption.append(follow)
                last = follow
            box = caption[0].box
            for x in caption:
                box = _union(box, x.box)
            left, right = self._span(p, line, box)
            table = m[1].lower().startswith("tab")
            above = self._region(p, lines, caption, box, left, right, up=True)
            below = self._region(p, lines, caption, box, left, right, up=False)
            region = above
            if table:
                region = below if below and (not above or below[1] - box[3] < 25) else above
                if below and above and (above[3] - above[1]) > 1.6 * (below[3] - below[1]):
                    region = above if box[1] - above[3] < below[1] - box[3] else below
            first, cut = caption[0], m.end()
            # The name of a figure holds no variable, so both forms begin alike.
            text = (first.rich if first.rich[:cut] == first.text[:cut] else first.text)[cut:]
            whole = Raw("para", text)
            for x in caption[1:]:
                self._append(whole, x)
            own = {id(x) for x in caption}
            covered = [x for x in lines if region and id(x) not in own and _inside(x.box, region)]
            taken.update(id(x) for x in (*caption, *covered))
            out.append(
                (
                    n,
                    Raw(
                        "table" if table else "figure",
                        " ".join(x.text for x in covered)[:5000] if table else "",
                        number=m[2].replace(" ", ""),
                        caption=whole.text,
                        image=self.image(p.number, region) if region else None,
                        page=p.number,
                        bbox=region or box,
                        confidence=0.8 if region else 0.4,
                    ),
                )
            )
        for n, line in enumerate(lines):
            if id(line) not in taken and self._formula(p, line):
                group, number = [line], None
                before = lines[n - 1] if n else None
                if (
                    before is not None
                    and id(before) not in taken
                    and len(before.text) < 14
                    and before.column == line.column
                    and line.box[1] - before.box[3] < 0.5 * self.body
                ):
                    group.insert(0, before)  # The numerator above a fraction bar.
                for follow in lines[n + 1 :]:
                    near = follow.box[1] - max(x.box[3] for x in group) < 0.9 * self.body
                    small = len(follow.text) < 14 or (
                        follow.math > 0.12
                        and len(re.findall(r"[A-Za-z]{4,}", follow.text)) < 3
                        and follow.width < 0.8 * (p.width / 2 if p.two else p.width)
                    )
                    if follow.column != line.column or not near or not small:
                        break
                    group.append(follow)
                box = group[0].box
                for x in group:
                    box = _union(box, x.box)
                    if found := _EQ_NUMBER.match(x.text):
                        number = found[2]
                taken.update(id(x) for x in group)
                left, right = self._span(p, line, box)
                own = {id(x) for x in group}
                beside = [
                    x.box for x in lines if id(x) not in own and x.box[0] < right > left < x.box[2]
                ]
                # A little air around it, but no strip of the lines above and below.
                top = max((b[3] for b in beside if b[3] <= box[1] + 5), default=box[1] - 4)
                foot = min((b[1] for b in beside if b[1] >= box[3] - 5), default=box[3] + 4)
                region = (left, max(box[1] - 4, top - 1), right, min(box[3] + 4, foot + 1))
                out.append(
                    (
                        n,
                        Raw(
                            "equation",
                            " ".join(x.text for x in group)[:5000],
                            number=number,
                            image=self.image(p.number, region),
                            page=p.number,
                            bbox=region,
                            confidence=0.7,
                        ),
                    )
                )
        return taken

    def _span(self, p: _Page, line: Line, box: Box) -> tuple[float, float]:
        margin = p.width * 0.07
        if not p.two or line.column == 0 or (box[0] < p.width / 2 - 20 < p.width / 2 + 20 < box[2]):
            return margin, p.width - margin
        middle = p.width / 2
        return (margin, middle - 2) if line.column == 1 else (middle + 2, p.width - margin)

    def _formula(self, p: _Page, line: Line) -> bool:
        """A displayed formula: mostly symbols, set away from the left edge of its column."""
        text = _EQ_NUMBER.sub(r"\1", line.text)
        words = re.findall(r"[A-Za-z]{4,}", text)
        left, right = self._span(p, line, line.box)
        numbered = bool(_EQ_NUMBER.match(line.text)) and line.box[2] > right - 40
        return (
            line.math > (0.25 if numbered else 0.45)
            and len(words) < 4
            and line.box[0] > left + 12
            and line.width < (right - left)
        )

    def _region(
        self, p: _Page, lines: list[Line], caption: list[Line], box: Box, left: float,
        right: float, *, up: bool,
    ) -> Box | None:  # fmt: skip
        """The drawing next to a caption, bounded by the nearest running text."""
        width = right - left
        stop = p.height * 0.05 if up else p.height * 0.95
        own = {id(x) for x in caption}
        for x in lines:
            if id(x) in own or x.box[2] < left or x.box[0] > right:
                continue
            prose = (
                x.width > 0.62 * min(width, p.width / 2 if p.two else width)
                and abs(x.size - self.body) < 0.6
                and x.math < 0.3
                and len(re.findall(r"[a-z]{2,}", x.text)) > 5
            ) or _CAPTION.match(x.text) or self._heading(x, p)  # fmt: skip
            if prose and up and x.box[3] <= box[1] + 2:
                stop = max(stop, x.box[3])
            elif prose and not up and x.box[1] >= box[3] - 2:
                stop = min(stop, x.box[1])
        top, bottom = (stop, box[1]) if up else (box[3], stop)
        frame = (left - 6, top - 3, right + 6, bottom + 3)
        # A clipped drawing may report bounds past its frame; a page background is not a drawing.
        inside: list[Box] = [
            (max(b[0], frame[0]), max(b[1], frame[1]), min(b[2], frame[2]), min(b[3], frame[3]))
            for b in p.objects
            if _inside(b, frame) and (b[2] - b[0] > 1 or b[3] - b[1] > 1)
            and (b[2] - b[0]) * (b[3] - b[1]) < 0.8 * p.width * p.height
        ]  # fmt: skip
        labels = [
            x.box
            for x in lines
            if id(x) not in own and x.box[0] >= left - 6 and x.box[2] <= right + 6
            and x.box[1] >= top - 1 and x.box[3] <= bottom + 1
        ]  # fmt: skip
        drawn = [b for b in inside if b[3] - b[1] > 20 or len(inside) > 8]
        if drawn:
            found = drawn[0]
            for b in inside:
                found = _union(found, b)
            # Text belongs to a drawing only when it touches it; a stray line above does not.
            for _ in range(4):
                near = (found[0] - 14, found[1] - 14, found[2] + 14, found[3] + 14)
                for b in labels:
                    if b[0] < near[2] and b[2] > near[0] and b[1] < near[3] and b[3] > near[1]:
                        found = _union(found, b)
        else:
            inside += labels
            if not inside:
                return None
            found = inside[0]
            for b in inside:
                found = _union(found, b)
        if found[3] - found[1] < 14 or found[2] - found[0] < 20:
            return None
        return (max(0, found[0] - 5), max(0, found[1] - 4), found[2] + 5, min(bottom, found[3] + 4))


def _untangle(text: str) -> str:
    """Undo the gaps small capitals leave ("I NTRODUCTION") and use ordinary case."""
    text = re.sub(r"\b([A-Z]) (?=[A-Z]{2})", r"\1", text.strip())
    return text.capitalize() if text.isupper() else text


def _union(a: Box, b: Box) -> Box:
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def _inside(a: Box, b: Box) -> bool:
    x, y = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
    return b[0] <= x <= b[2] and b[1] <= y <= b[3]


def read_pdf(
    data: bytes, progress: Callable[[int, int], None] = lambda done, total: None
) -> tuple[RawPaper, "_Reader"]:
    reader = _Reader(data, progress)
    return reader.read(), reader
