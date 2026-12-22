"""Read the structure of a LaTeX source archive without running TeX (m33 §4.1).

This is a text reader, not an engine: nothing in the archive is executed or written to disk, and
every expansion is bounded. What it cannot understand it leaves out or shows as plain text.
"""

import gzip
import io
import re
import tarfile
import unicodedata
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from posixpath import dirname, join, normpath, splitext

from .paper_blocks import Raw, RawPaper, Unreadable

MAX_FILES = 5000
MAX_FILE = 50_000_000
MAX_ARCHIVE = 200_000_000
MAX_TEX = 5_000_000
IMAGE_TYPES = (".pdf", ".png", ".jpg", ".jpeg")

type Files = dict[str, bytes]


def _safe(name: str) -> str | None:
    path = normpath(name.replace("\\", "/")).removeprefix("./")
    return None if path.startswith(("/", "..")) or path in ("", ".") or "\x00" in path else path


def unpack(data: bytes) -> Files:
    """Read a .tar.gz, .tar, .zip or gzipped single file into memory, regular files only."""
    files: Files = {}
    total = 0

    def keep(name: str, size: int, read: Callable[[], bytes]) -> None:
        nonlocal total
        path = _safe(name)
        total += size
        if len(files) >= MAX_FILES or size > MAX_FILE or total > MAX_ARCHIVE:
            raise Unreadable("too_large")
        if path is not None:
            files[path] = read()

    try:
        if data[:4] == b"PK\x03\x04":
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for info in archive.infolist():
                    if not info.is_dir() and (info.external_attr >> 28) in (0, 8):
                        with archive.open(info) as source:
                            body = source.read(MAX_FILE + 1)
                        keep(info.filename, len(body), lambda body=body: body)  # type: ignore[misc]
            return files
        if data[:2] == b"\x1f\x8b":
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as packed:
                data = packed.read(MAX_ARCHIVE + 1)
            if len(data) > MAX_ARCHIVE:
                raise Unreadable("too_large")
        try:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
                for member in tar:
                    if member.isfile():
                        source_file = tar.extractfile(member)
                        if source_file is not None:
                            keep(member.name, member.size, source_file.read)
        except tarfile.ReadError:
            keep("main.tex", len(data), lambda: data)
    except (OSError, EOFError, zlib.error, zipfile.BadZipFile, tarfile.TarError, RuntimeError):
        raise Unreadable("archive_invalid") from None
    return files


def _decode(data: bytes) -> str:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    return text.replace("\r\n", "\n").replace("\r", "\n")


_COMMENT = re.compile(r"(?<!\\)((?:\\\\)*)%.*(?:\n[ \t]*)?")
_VERBATIM = re.compile(r"\\begin\{(verbatim|lstlisting|minted)\*?\}.*?\\end\{\1\*?\}", re.S)


def _uncomment(text: str) -> str:
    out, last = [], 0

    def plain(part: str) -> str:
        part = re.sub(r"\\begin\{comment\}.*?\\end\{comment\}", "", part, flags=re.S)
        # A comment also swallows its line break, except where a blank line follows.
        return re.sub(
            r"(?<!\\)((?:\\\\)*)%[^\n]*(\n[ \t]*(?=\n)|\n[ \t]*)?",
            lambda m: m[1] + ("\n" if m[2] and _blank_after(m) else ""),
            part,
        )

    for found in _VERBATIM.finditer(text):
        out += [plain(text[last : found.start()]), found[0]]
        last = found.end()
    return "".join([*out, plain(text[last:])])


def _blank_after(m: re.Match[str]) -> bool:
    return m.string[m.end() : m.end() + 1] == "\n"


_INPUT = re.compile(r"\\(?:input|include|subfile)(?![A-Za-z])\s*(?:\{([^{}]+)\}|([^\s{}\\]+))")
_IMPORT = re.compile(r"\\(?:sub)?import\*?\s*\{([^{}]*)\}\s*\{([^{}]+)\}")


def _find(files: Files, name: str, base: str, kinds: tuple[str, ...]) -> str | None:
    name = name.strip().strip('"')
    lower = {k.lower(): k for k in files}
    for folder in (base, ""):
        for kind in ("", *kinds):
            path = _safe(join(folder, name + kind))
            if path and path.lower() in lower:
                return lower[path.lower()]
    return None


def _inline(files: Files, path: str, depth: int = 0, budget: list[int] | None = None) -> str:
    budget = [MAX_TEX] if budget is None else budget
    text = _uncomment(_decode(files[path]))
    budget[0] -= len(text)
    if depth > 12 or budget[0] < 0:
        raise Unreadable("too_large")
    if depth:
        body = re.search(r"\\begin\{document\}(.*?)\\end\{document\}", text, re.S)
        text = body[1] if body else text

    def load(name: str) -> str:
        found = _find(files, name, dirname(path), (".tex",))
        if found is None or not found.lower().endswith((".tex", ".bbl", ".txt", ".tikz", ".pgf")):
            return ""
        return _inline(files, found, depth + 1, budget)

    text = _IMPORT.sub(lambda m: load(join(m[1], m[2])), text)
    return _INPUT.sub(lambda m: load(m[1] or m[2]), text)


def _main(files: Files) -> str:
    found = []
    for path, data in files.items():
        if path.lower().endswith((".tex", ".ltx")) and len(data) <= MAX_TEX:
            text = _uncomment(_decode(data))
            if re.search(r"\\document(?:class|style)", text) and "\\begin{document}" in text:
                score = ("\\title" in text, "\\input" in text or "\\section" in text, len(text))
                found.append((score, path))
    if not found:
        raise Unreadable("no_main_file")
    return max(found)[1]


# --- reading arguments -------------------------------------------------------------------------


def _group(text: str, at: int, opening: str = "{", closing: str = "}") -> tuple[str, int] | None:
    """The bracketed argument starting at or after ``at``, and the index after it."""
    while at < len(text) and text[at] in " \t\n":
        at += 1
    if at >= len(text) or text[at] != opening:
        return None
    depth, i = 0, at
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "{" and opening == "[":
            inner = _group(text, i)
            if inner is None:
                return None
            i = inner[1]
            continue
        if c == opening:
            depth += 1
        elif c == closing:
            depth -= 1
            if not depth:
                return text[at + 1 : i], i + 1
        i += 1
    return None


def _token(text: str, at: int) -> tuple[str, int]:
    """One argument in TeX's sense: a group, a command or a character."""
    if group := _group(text, at):
        return group
    while at < len(text) and text[at] in " \t\n":
        at += 1
    if command := re.compile(r"\\(?:[A-Za-z@]+|.)", re.S).match(text, at):
        return command[0], command.end()
    return text[at : at + 1], at + 1


@dataclass(slots=True)
class _Macro:
    args: int
    default: str | None
    body: str


def _macros(text: str) -> tuple[dict[str, _Macro], str]:
    """Take simple definitions out of the source. Anything clever is left undefined."""
    found: dict[str, _Macro] = {}
    out, last = [], 0
    for m in re.finditer(
        r"\\(?:(newcommand|renewcommand|providecommand|DeclareRobustCommand)\*?"
        r"|(DeclareMathOperator)(\*?)|((?:long|global)?\\?[gex]?def)(?=\s*\\))",
        text,
    ):
        if m.start() < last:
            continue
        i = m.end()
        if m[4]:
            head = re.compile(r"\s*\\([A-Za-z@]+)((?:#\d)*)\s*(?=\{)").match(text, i)
            body = _group(text, head.end()) if head else None
            if head is None or body is None:
                continue
            name, args, default = head[1], head[2].count("#"), None
            value, i = body
        else:
            raw, i = _token(text, i)
            name = raw.strip().removeprefix("\\")
            args, default = 0, None
            if m[1]:
                if count := _group(text, i, "[", "]"):
                    args, i = int(count[0]) if count[0].strip().isdigit() else 0, count[1]
                    if fallback := _group(text, i, "[", "]"):
                        default, i = fallback
            body = _group(text, i)
            if body is None or not name:
                continue
            value, i = body
            if m[2]:
                value = f"\\operatorname{m[3]}{{{value}}}"
        out.append(text[last : m.start()])
        last = i
        if name not in _BUILTIN and len(value) < 5000:
            found[name] = _Macro(min(args, 9), default, value)
    out.append(text[last:])
    return found, "".join(out)


_COMMAND = re.compile(r"\\([A-Za-z@]+)\*?")


# TeX hands these a macro as one argument; its expansion must stay one.
_WANTS_ONE = re.compile(
    r"(?:[_^]|\\(?:hat|tilde|bar|vec|dot|ddot|check|breve|widehat|widetilde|overline|underline"
    r"|sqrt|frac|math[a-z]+|boldsymbol|bm|text[a-z]*|operatorname))\s*$"
)


def _expand(text: str, macros: dict[str, _Macro]) -> str:
    if not macros:
        return text
    pattern = re.compile(
        r"\\(" + "|".join(sorted(map(re.escape, macros), key=len, reverse=True)) + r")(?![A-Za-z@])"
    )
    limit = 3 * len(text) + 1_000_000
    for _ in range(12):
        out, last, changed = [], 0, False
        for m in pattern.finditer(text):
            if m.start() < last:
                continue
            macro, i = macros[m[1]], m.end()
            values = []
            if macro.default is not None:
                option = _group(text, i, "[", "]")
                values.append(option[0] if option else macro.default)
                i = option[1] if option else i
            for _n in range(macro.args - len(values)):
                value, i = _token(text, i)
                values.append(value)
            body = re.sub(
                r"#(\d)",
                lambda a, v=values: v[int(a[1]) - 1] if 0 < int(a[1]) <= len(v) else "",  # type: ignore[misc]
                macro.body,
            )
            # Keep "\foo bar" from gluing the expansion's last command onto the next word.
            if re.search(r"\\[A-Za-z@]+$", body) and text[i : i + 1].isalpha():
                body += " "
            before = text[max(last, m.start() - 20) : m.start()]
            if _WANTS_ONE.search(before) and "\\begin" not in body and "\\end" not in body:
                body = "{" + body + "}"
            out += [text[last : m.start()], body]
            last, changed = i, True
        if not changed:
            return text
        text = "".join([*out, text[last:]])
        if len(text) > limit:
            raise Unreadable("too_large")
    return text


# --- text --------------------------------------------------------------------------------------

_ACCENTS = {
    "`": "\u0300", "'": "\u0301", "^": "\u0302", "~": "\u0303", '"': "\u0308", "=": "\u0304",
    ".": "\u0307", "u": "\u0306", "v": "\u030c", "H": "\u030b", "c": "\u0327", "k": "\u0328",
    "r": "\u030a", "d": "\u0323", "b": "\u0331",
}  # fmt: skip
_SYMBOLS = {
    "ss": "ß", "ae": "æ", "AE": "Æ", "oe": "œ", "OE": "Œ", "o": "ø", "O": "Ø", "l": "ł", "L": "Ł",
    "aa": "å", "AA": "Å", "i": "ı", "j": "ȷ", "ldots": "…", "dots": "…", "textellipsis": "…",
    "textendash": "–", "textemdash": "—", "textbackslash": "\\", "copyright": "©", "S": "§",
    "P": "¶", "dag": "†", "ddag": "‡", "textdagger": "†", "textdegree": "°", "textbar": "|",
    "textless": "<", "textgreater": ">", "textasciitilde": "~", "texttildelow": "~", "LaTeX":
    "LaTeX", "TeX": "TeX", "BibTeX": "BibTeX", "pounds": "£", "euro": "€", "textquotedblleft": "“",
    "textquotedblright": "”", "textquoteright": "’", "textquoteleft": "‘", "textregistered": "®",
    "texttrademark": "™", "checkmark": "✓", "cmark": "✓", "xmark": "✗", "eg": "e.g.", "ie": "i.e.",
    "etal": "et al.", "etc": "etc.", "textperiodcentered": "·", "textbullet": "•", "bullet": "•",
    "quad": " ", "qquad": " ", "space": " ", "newline": " ", "linebreak": " ", "par": "\n\n",
    "slash": "/", "nobreakspace": " ", "today": "",
}  # fmt: skip
# Commands whose arguments say how, not what. The value is how many arguments to drop.
_DROP = {
    "vspace": 1, "hspace": 1, "vskip": 0, "label": 1, "index": 1, "color": 1, "setlength": 2,
    "addtolength": 2, "setcounter": 2, "addtocounter": 2, "pagestyle": 1, "thispagestyle": 1,
    "bibliographystyle": 1, "bibliography": 1, "includegraphics": 1, "phantomsection": 0,
    "fontsize": 2, "fontfamily": 1, "selectfont": 0, "enlargethispage": 1, "addcontentsline": 3,
    "captionsetup": 1, "renewcommand": 2, "newcommand": 2, "rule": 2, "hypersetup": 1,
    "bibinfo": 1, "bibfield": 1, "bibnamefont": 0, "bibfnamefont": 0, "textcolor": 1,
    "colorbox": 1, "rowcolor": 1, "columncolor": 1, "cellcolor": 1, "arrayrulecolor": 1,
    "raisebox": 1, "rotatebox": 1, "scalebox": 1, "resizebox": 2, "parbox": 1, "fcolorbox": 2,
    "makebox": 0, "framebox": 0, "usepackage": 1, "definecolor": 3, "graphicspath": 1,
    "newtheorem": 2, "theoremstyle": 1, "vphantom": 1, "hphantom": 1, "phantom": 1,
    "DeclareUnicodeCharacter": 2, "pdfoutput": 0, "newcolumntype": 2, "addbibresource": 1,
    "crefname": 3, "Crefname": 3, "urlstyle": 1, "hyphenation": 1, "allowdisplaybreaks": 0,
    "numberwithin": 2, "input": 1, "footnotemark": 0, "bibcommenthead": 0, "natexlab": 0, "penalty": 0, "thanks": 1,
    "iclrfinalcopy": 0, "newif": 1, "setlist": 1, "let": 0, "providecommand": 2,
}  # fmt: skip
_BUILTIN = frozenset(
    ("section", "subsection", "subsubsection", "paragraph", "caption", "label", "ref", "cite",
     "footnote", "begin", "end", "item", "title", "author", "bibitem", "newblock", "eqref")
)  # fmt: skip
_REFS = re.compile(
    r"\\(ref|eqref|labelcref|cref|Cref|autoref|vref|pageref|nameref|subref)\*?(?![A-Za-z])"
)
_CITES = re.compile(
    r"\\([Cc]ite[A-Za-z]*|parencite|textcite|autocite|footcite|supercite)\*?(?![A-Za-z])"
)
_MATH = re.compile(
    r"(?<!\\)\$((?:[^$\\]|\\.)+?)\$|\\\((.+?)\\\)|\\ensuremath\s*\{((?:[^{}]|\{[^{}]*\})*)\}", re.S
)
_HIDE = "\ue000"


@dataclass(slots=True)
class _Reader:
    files: Files
    labels: dict[str, str] = field(default_factory=dict)
    cites: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def math(self, latex: str) -> str:
        latex = re.sub(r"\\label\s*\{[^{}]*\}", "", latex)
        latex = _REFS.sub("\\\\text", latex)
        # KaTeX has no \mbox-with-math trouble, but does not know these.
        for old, new in (
            (r"\\boldmath(?![A-Za-z])", ""),
            (r"\\bm(?![A-Za-z])", r"\\boldsymbol"),
            (r"\\mathds(?![A-Za-z])", r"\\mathbb"),
            (r"\\mathbbm(?![A-Za-z])", r"\\mathbb"),
            (r"\\(?:nonumber|notag|displaylimits|xspace|allowbreak)(?![A-Za-z])", ""),
            (r"\\mbox(?![A-Za-z])", r"\\text"),
            (r"\\(?:hfill|hfil)(?![A-Za-z])", r"\\quad "),
        ):
            latex = re.sub(old, new, latex)
        return re.sub(r"\s+", " ", latex).strip()

    def text(self, source: str, *, notes: bool = True) -> str:
        """Readable text; formulas stay as ``$…$`` and a literal dollar becomes ``\\$``."""
        kept: list[str] = []

        def keep(value: str) -> str:
            kept.append(value)
            return f"{_HIDE}{len(kept) - 1}{_HIDE}"

        source = source.replace(_HIDE, "")
        source = re.sub(
            r"\\verb\*?([^A-Za-z\s*])(.*?)\1", lambda m: keep(m[2].replace("$", "\\$")), source
        )
        source = _MATH.sub(
            lambda m: keep("$" + self.math(m[1] or m[2] or m[3] or "") + "$"), source
        )
        text = self._plain(source, keep, notes)
        text = re.sub(r"[ \t\n]+", " ", text)
        text = re.sub(r" +([,.;:!?)\]])", r"\1", text)
        for _ in range(3):
            if _HIDE not in text:
                break
            text = re.sub(
                f"{_HIDE}(\\d+){_HIDE}",
                lambda m: kept[int(m[1])] if int(m[1]) < len(kept) else "",
                text,
            )
        return unicodedata.normalize("NFC", text).strip()

    def _plain(self, s: str, keep: Callable[[str], str], notes: bool, depth: int = 0) -> str:
        if depth > 40:
            return ""
        out: list[str] = []
        i = 0
        while i < len(s):
            c = s[i]
            if c != "\\":
                if c in "{}":
                    i += 1
                elif c == "~":
                    out.append(" ")
                    i += 1
                elif s.startswith("---", i):
                    out.append("—")
                    i += 3
                elif s.startswith("--", i):
                    out.append("–")
                    i += 2
                elif s.startswith("``", i):
                    out.append("“")
                    i += 2
                elif s.startswith("''", i):
                    out.append("”")
                    i += 2
                else:
                    out.append("\\$" if c == "$" else c)
                    i += 1
                continue
            command = _COMMAND.match(s, i)
            if command is None:
                mark = s[i + 1 : i + 2]
                i += 2
                if mark in _ACCENTS and mark:
                    value, i = _token(s, i)
                    out.append(self._accent(mark, value, keep, notes, depth))
                elif mark == "$":
                    out.append(keep("\\$"))
                elif mark == "\\":
                    if option := _group(s, i, "[", "]"):
                        i = option[1]
                    out.append(" ")
                elif mark in "%&#_{}":
                    out.append(mark)
                elif mark in " ,;:!/\n":
                    out.append("" if mark in "!/" else " ")
                continue
            name, end = command[1], command.end()
            if ref := _REFS.match(s, i):
                target = _group(s, ref.end())
                if target:
                    out.append(self._ref(ref[1], target[0]))
                    i = target[1]
                    continue
            if cite := _CITES.match(s, i):
                i = cite.end()
                option = _group(s, i, "[", "]")
                pre = []
                while option:
                    pre.append(option[0])
                    i = option[1]
                    option = _group(s, i, "[", "]")
                target = _group(s, i)
                if target:
                    i = target[1]
                    keys = [k.strip() for k in target[0].split(",") if k.strip()]
                    marks = ", ".join(dict.fromkeys(self.cites.get(k, "?") for k in keys))
                    note = self._plain(pre[-1], keep, False, depth + 1) if pre else ""
                    out.append(f"[{marks}{', ' + note if note.strip() else ''}]")
                continue
            i = end
            if name in _ACCENTS and len(name) == 1:
                value, i = _token(s, i)
                out.append(self._accent(name, value, keep, notes, depth))
            elif name in _SYMBOLS:
                out.append(_SYMBOLS[name])
                # TeX swallows the space after a command word.
                if s[i : i + 2] == "{}":
                    i += 2
                elif len(name) <= 2 and name not in ("eg", "ie"):
                    while s[i : i + 1] == " ":
                        i += 1
            elif name in ("footnote", "footnotetext"):
                if option := _group(s, i, "[", "]"):
                    i = option[1]
                value, i = _token(s, i)
                if notes:
                    self.notes.append(value)
            elif name in ("href", "texorpdfstring"):
                first, i = _token(s, i)
                second, i = _token(s, i)
                out.append(self._plain(second if name == "href" else first, keep, notes, depth + 1))
            elif name in ("url", "nolinkurl", "path"):
                value, i = _token(s, i)
                out.append(value.replace("$", "\\$"))
            elif name == "xspace":
                if re.match(r"[\w($\\\ue000]", s[i : i + 1]):
                    out.append(" ")
            elif name == "frac":
                top, i = _token(s, i)
                low, i = _token(s, i)
                out.append(f"{top}/{low}")
            elif name in ("begin", "end"):
                _value, i = _token(s, i)
            elif name in _DROP:
                while option := _group(s, i, "[", "]"):
                    i = option[1]
                for _ in range(_DROP[name]):
                    _value, i = _token(s, i)
                    while option := _group(s, i, "[", "]"):
                        i = option[1]
            else:
                if option := _group(s, i, "[", "]"):
                    if "=" in option[0] or not option[0].strip():
                        i = option[1]
                if group := _group(s, i) if s[i : i + 1] in "{" else None:
                    out.append(self._plain(group[0], keep, notes, depth + 1))
                    i = group[1]
        return "".join(out)

    def _accent(
        self, mark: str, value: str, keep: Callable[[str], str], notes: bool, depth: int
    ) -> str:
        base = "i" if value == "\\i" else "j" if value == "\\j" else value
        if base.startswith("\\"):
            base = self._plain(base, keep, notes, depth + 1)
        base = base.strip()
        return base[:1] + _ACCENTS[mark] + base[1:] if base else ""

    def _ref(self, name: str, raw: str) -> str:
        parts = []
        for key in raw.split(","):
            value = self.labels.get(key.strip())
            kind, number = value.split(":", 1) if value else ("", "?")
            if name == "eqref":
                parts.append(f"({number})")
            elif name in ("cref", "Cref", "autoref", "vref") and kind:
                parts.append(f"{kind} {number}")
            else:
                parts.append(number)
        return ", ".join(parts)


# --- structure ---------------------------------------------------------------------------------

_SECTIONS = {"chapter": 1, "section": 1, "subsection": 2, "subsubsection": 3}
_EQUATIONS = frozenset(
    ("equation", "align", "gather", "multline", "eqnarray", "displaymath", "flalign", "alignat",
     "math", "dmath")
)  # fmt: skip
_FIGURES = frozenset(
    ("figure", "wrapfigure", "SCfigure", "sidewaysfigure", "teaserfigure", "marginfigure")
)
_TABLES = frozenset(("table", "wraptable", "sidewaystable", "longtable", "margintable"))
_TABULAR = ("tabular", "tabularx", "tabulary", "tabu", "longtable", "array", "tblr")
_LISTS = frozenset(("itemize", "enumerate", "description", "compactitem", "compactenum",
                    "inparaenum"))  # fmt: skip
_SKIP = frozenset(
    ("tikzpicture", "pgfpicture", "CCSXML", "comment", "filecontents", "picture", "axis",
     "IEEEkeywords", "keywords")
)  # fmt: skip
_CODE = frozenset(("verbatim", "lstlisting", "minted", "algorithmic", "algorithm2e", "Verbatim"))
_BREAK = re.compile(
    r"\\begin\s*\{([A-Za-z@]+)(\*?)\}|\\(chapter|section|subsection|subsubsection|paragraph"
    r"|subparagraph|appendix|bibliography|printbibliography|maketitle|tableofcontents|item"
    r"|captionof|abstract)(\*?)(?![A-Za-z@])|\\\[|(?<!\\)\$\$|\n[ \t]*\n\s*|\\par(?![A-Za-z])"
    r"|\\(?:footnote|thanks)(?=\s*[\[{])"
)


def _until(text: str, name: str, at: int) -> tuple[str, int]:
    depth = 1
    for m in re.compile(r"\\(begin|end)\s*\{" + re.escape(name) + r"\}").finditer(text, at):
        depth += 1 if m[1] == "begin" else -1
        if not depth:
            return text[at : m.start()], m.end()
    return text[at:], len(text)


class _Walker:
    def __init__(self, reader: _Reader, theorems: dict[str, str], by_section: bool) -> None:
        self.r, self.theorems, self.by_section = reader, theorems, by_section
        self.counter = [0, 0, 0]
        self.appendix = False
        self.numbers = {"figure": 0, "table": 0, "equation": 0}
        self.theorem_count: dict[str, int] = {}
        self.items: list[Raw] = []
        self.pending = ""

    # Numbers come first, on their own pass, so a reference to a later figure resolves.
    def section(self, level: int) -> str:
        self.counter[level - 1] += 1
        for deeper in range(level, 3):
            self.counter[deeper] = 0
        if level == 1 and self.by_section:
            self.numbers["equation"] = 0
        return self.where(level)

    def where(self, level: int = 3) -> str:
        parts = [str(n) for n in self.counter[:level]]
        if self.appendix:
            parts[0] = chr(64 + min(26, max(1, self.counter[0])))
        while len(parts) > 1 and parts[-1] == "0":
            parts.pop()
        return ".".join(parts)

    def number(self, kind: str) -> str:
        self.numbers[kind] += 1
        if kind == "equation" and self.by_section:
            return f"{self.where(1)}.{self.numbers[kind]}"
        return str(self.numbers[kind])

    def label(self, source: str, kind: str, number: str) -> None:
        for m in re.finditer(r"\\label\s*\{([^{}]+)\}", source):
            self.r.labels.setdefault(m[1].strip(), f"{kind}:{number}")

    def flush(self, text: str) -> None:
        self.pending += text

    def end_para(self) -> None:
        source, self.pending = self.pending, ""
        text = self.r.text(source)
        if len(text) > 1 and re.search(r"\w", text):
            self.items.append(Raw("para", text))
        while self.r.notes:
            note = self.r.text(self.r.notes.pop(0), notes=False)
            if len(note) > 2:
                self.items.append(Raw("footnote", note))

    def walk(self, text: str, depth: int = 0) -> None:
        if depth > 30:
            return
        i = 0
        marker: list[str] = []
        while m := _BREAK.search(text, i):
            self.flush(text[i : m.start()])
            i = m.end()
            env, command = m[1], m[3]
            if env:
                star = m[2]
                if env in _EQUATIONS:
                    body, i = _until(text, env + star, i)
                    self.equation(env, body, bool(star))
                    continue
                if env in ("itemize", "enumerate", "description") or env in _LISTS:
                    body, i = _until(text, env + star, i)
                    self.end_para()
                    self.listing(env, body, depth)
                    continue
                self.environment(env, star, text, i, depth)
                _body, i = _until(text, env + star, i)
                continue
            if command in _SECTIONS:
                self.end_para()
                i = self.heading(command, bool(m[4]), text, i)
            elif command in ("paragraph", "subparagraph"):
                self.end_para()
                title, i = _token(text, i)
                title = title.strip()
                self.flush(title + ("" if title[-1:] in ".:?!。" else ".") + " ")
            elif command == "appendix":
                self.end_para()
                self.appendix = True
                self.counter = [0, 0, 0]
            elif command == "abstract":
                if group := _group(text, i):
                    self.end_para()
                    self.items.append(Raw("heading", "Abstract", 1))
                    self.walk(group[0], depth + 1)
                    self.end_para()
                    i = group[1]
            elif command == "item":
                self.end_para()
            elif command == "bibliography":
                self.end_para()
                _names, i = _token(text, i)
            elif command is None and m[0] == "\\[":
                end = text.find("\\]", i)
                end = len(text) if end < 0 else end
                self.equation("displaymath", text[i:end], True)
                i = end + 2
            elif command is None and m[0] == "$$":
                end = text.find("$$", i)
                end = len(text) if end < 0 else end
                self.equation("displaymath", text[i:end], True)
                i = end + 2
            elif m[0].startswith(("\\footnote", "\\thanks")):
                # Keep a note with blank lines in it attached to its sentence.
                j = i
                if option := _group(text, j, "[", "]"):
                    j = option[1]
                value, i = _token(text, j)
                self.flush("\\footnote{" + re.sub(r"\n\s*\n", " ", value) + "}")
            elif command is None:
                self.end_para()
        self.flush(text[i:])
        marker.clear()

    def heading(self, command: str, star: bool, text: str, i: int) -> int:
        if option := _group(text, i, "[", "]"):
            i = option[1]
        title, i = _token(text, i)
        level = _SECTIONS[command]
        number = None if star else self.section(level)
        after = re.compile(r"\s*\\label\s*\{[^{}]+\}").match(text, i)
        if number:
            self.label(title + (after[0] if after else ""), "Section", number)
        self.items.append(Raw("heading", self.r.text(title, notes=False), level, number))
        return after.end() if after else i

    def listing(self, env: str, body: str, depth: int) -> None:
        parts = re.split(r"\\item(?![A-Za-z])", self._shield(body))
        for n, part in enumerate(parts[1:], 1):
            part = part.replace("\x01", "\\item")
            lead = f"{n}. " if env in ("enumerate", "compactenum", "inparaenum") else "• "
            if option := _group(part, 0, "[", "]"):
                lead, part = option[0].strip() + " ", part[option[1] :]
            self.end_para()
            self.flush(lead)
            self.walk(part.strip(), depth + 1)
            self.end_para()

    @staticmethod
    def _shield(body: str) -> str:
        """Hide the items of nested lists from the split."""
        out, depth, last = [], 0, 0
        for m in re.finditer(r"\\(begin|end)\s*\{([A-Za-z]+)\*?\}|\\item(?![A-Za-z])", body):
            if m[2] in _LISTS:
                depth += 1 if m[1] == "begin" else -1
            elif m[0] == "\\item" and depth > 0:
                out.append(body[last : m.start()] + "\x01")
                last = m.end()
        return "".join([*out, body[last:]])

    def environment(self, env: str, star: str, text: str, i: int, depth: int) -> None:
        body, _end = _until(text, env + star, i)
        if env in _SKIP:
            return
        if env in _FIGURES or (env == "center" and "\\includegraphics" in body
                               and "\\begin{tabular" not in body):  # fmt: skip
            self.figure(body, numbered=env != "center")
        elif env in _TABLES or env in _TABULAR:
            self.table(text[i - len(f"\\begin{{{env}{star}}}") : _end] if env in _TABULAR
                       else body, numbered=env not in _TABULAR or env == "longtable")  # fmt: skip
        elif env == "abstract":
            self.end_para()
            self.items.append(Raw("heading", "Abstract", 1))
            self.walk(body, depth + 1)
            self.end_para()
        elif env == "thebibliography":
            self.end_para()
            self.bibliography(body)
        elif env in _CODE or env.startswith("algorithm"):
            self.end_para()
            self.code(body)
        elif env in self.theorems:
            self.end_para()
            name = self.theorems[env]
            self.theorem_count[env] = self.theorem_count.get(env, 0) + 1
            number = str(self.theorem_count[env])
            self.label(body, name, number)
            title = ""
            if option := _group(body, 0, "[", "]"):
                title, body = f" ({option[0]})", body[option[1] :]
            self.flush(f"{name}{'' if star else ' ' + number}{title}. ")
            self.walk(body, depth + 1)
            self.end_para()
        else:
            if env in ("minipage", "multicols", "adjustbox", "adjustwidth", "subequations"):
                while option := _group(body, 0, "[", "]"):
                    body = body[option[1] :]
                if group := _group(body, 0):
                    body = body[group[1] :]
            if env == "proof":
                self.end_para()
                self.flush("Proof. ")
            self.walk(body, depth + 1)
            if env in ("proof", "quote", "quotation", "center"):
                self.end_para()

    def equation(self, env: str, body: str, star: bool) -> None:
        self.end_para()
        if env == "math":
            self.flush("$" + body + "$")
            return
        number = None
        tag = re.search(r"\\tag\*?\s*\{([^{}]*)\}", body)
        if tag:
            number = self.r.text(tag[1], notes=False)[:20]
            self.label(body, "Eq.", number)
        elif not star and env != "displaymath":
            rows = [body]
            if env in ("align", "eqnarray", "gather", "flalign", "alignat"):
                rows = [r for r in re.split(r"\\\\(?:\[[^\]]*\])?", _hide_inner(body)) if r.strip()]
            first = last = None
            for row in rows:
                if re.search(r"\\(?:nonumber|notag)(?![A-Za-z])", row):
                    continue
                last = self.number("equation")
                first = first or last
                self.label(row, "Eq.", last)
            number = first if first == last else f"{first}-{last}"
        while note := re.search(r"\\footnote(?:text)?(?=\{)", body):
            value, end = _token(body, note.end())
            self.r.notes.append(value)
            body = body[: note.start()] + body[end:]
        latex = re.sub(r"\\tag\*?\s*\{[^{}]*\}|\\label\s*\{[^{}]*\}", "", body).strip()
        if env == "alignat" and (count := _group(latex, 0)):
            latex = latex[count[1] :]
        latex = self.r.math(latex).strip("\\ ,") if latex.endswith("\\\\") else self.r.math(latex)
        if env in ("align", "flalign", "alignat"):
            latex = f"\\begin{{aligned}}{latex}\\end{{aligned}}"
        elif env == "eqnarray":
            latex = f"\\begin{{array}}{{rcl}}{latex}\\end{{array}}"
        elif env in ("gather", "multline"):
            latex = f"\\begin{{gathered}}{latex}\\end{{gathered}}"
        if latex:
            self.items.append(Raw("equation", latex, number=number, latex=latex))

    def caption(self, body: str) -> str:
        found = []
        for m in re.finditer(r"\\caption(?:of\s*\{[a-z]+\})?\*?(?=\s*[\[{])", body):
            i = m.end()
            if option := _group(body, i, "[", "]"):
                i = option[1]
            if group := _group(body, i):
                found.append(self.r.text(group[0], notes=False))
        return found[-1] if found else ""

    def figure(self, body: str, *, numbered: bool) -> None:
        self.end_para()
        if "\\includegraphics" not in body and "\\begin{tabular" in body:
            self.table(body, numbered=numbered)
            return
        if "\\includegraphics" not in body and re.search(r"\\begin\{algorithm", body):
            self.walk(body)
            return
        outer = re.sub(r"\\begin\{(subfigure|subtable)\*?\}.*?\\end\{\1\*?\}", "", body, flags=re.S)
        caption = self.caption(outer) or self.caption(body)
        number = self.number("figure") if numbered and "\\caption" in body else None
        if number:
            self.label(body, "Figure", number)
        paths = []
        for m in re.finditer(r"\\(?:includegraphics|epsfig|psfig)\*?", body):
            i = m.end()
            if option := _group(body, i, "[", "]"):
                i = option[1]
            if group := _group(body, i):
                name = group[0]
                if file := re.search(r"file(?:name)?\s*=\s*([^,]+)", name):
                    name = file[1]
                # A name may sit inside a switch such as \\iftoggle{hq}{a.pdf}{b.jpg}.
                names = [name, *re.findall(r"[^{}]+\.(?:pdf|png|jpe?g)", name, re.I)]
                found = None
                for candidate in names:
                    for base in ("", *self.graphics):
                        found = found or _find(self.r.files, candidate, base, IMAGE_TYPES)
                if found and splitext(found)[1].lower() in IMAGE_TYPES:
                    paths.append(found)
        if not paths and not caption:
            return
        self.items.append(
            Raw(
                "figure",
                number=number,
                caption=caption,
                image="\n".join(dict.fromkeys(paths[:24])) or None,
                confidence=1 if paths else 0.5,
            )
        )

    graphics: tuple[str, ...] = ()

    def table(self, body: str, *, numbered: bool) -> None:
        self.end_para()
        caption = self.caption(body)
        number = self.number("table") if numbered and "\\caption" in body else None
        if number:
            self.label(body, "Table", number)
        rows: list[list[dict[str, object]]] = []
        for name in _TABULAR:
            for m in re.finditer(r"\\begin\s*\{" + name + r"(\*?)\}", body):
                inner, _end = _until(body, name + m[1], m.end())
                while option := _group(inner, 0, "[", "]"):
                    inner = inner[option[1] :]
                for _ in range(2 if name in ("tabularx", "tabulary") or m[1] else 1):
                    if group := _group(inner, 0):
                        inner = inner[group[1] :]
                rows += self.cells(inner)
            if rows:
                break
        text = " ".join(str(c["text"]) for row in rows for c in row)[:20_000]
        if rows or caption:
            self.items.append(
                Raw(
                    "table",
                    text,
                    number=number,
                    caption=caption,
                    cells=rows or None,  # type: ignore[arg-type]
                    confidence=1 if rows else 0.4,
                )  # fmt: skip
            )

    def cells(self, inner: str) -> list[list[dict[str, object]]]:
        rows: list[list[dict[str, object]]] = []
        inner = re.sub(r"\\caption(?:\[[^\]]*\])?\{(?:[^{}]|\{[^{}]*\})*\}", "", inner)
        first_rule: int | None = None
        for raw in re.split(r"\\\\(?:\s*\[[^\]]*\])?|\\tabularnewline(?![A-Za-z])",
                            _hide_inner(inner)):  # fmt: skip
            ruled = re.search(r"\\(?:midrule|hline|cmidrule|cline|specialrule)", raw)
            if ruled and rows and first_rule is None:
                first_rule = len(rows)
            raw = re.sub(
                r"\\(?:toprule|midrule|bottomrule|hline|endhead|endfirsthead|endfoot|endlastfoot"
                r"|addlinespace(?:\[[^\]]*\])?|(?:cmidrule|cline)(?:\([^)]*\)|\[[^\]]*\])?\{[^{}]*\}"
                r"|specialrule\{[^{}]*\}\{[^{}]*\}\{[^{}]*\}|noalign\{[^{}]*\})(?![A-Za-z])"
                r"|\\Xhline\{[^{}]*\}",
                "",
                raw,
            )
            if not raw.strip():
                continue
            row: list[dict[str, object]] = []
            for part in re.split(r"(?<!\\)&", raw):
                cell: dict[str, object] = {}
                for name in ("multicolumn", "multirow"):
                    if m := re.search(r"\\" + name + r"\*?(?:\[[^\]]*\])?", part):
                        span, i = _token(part, m.end())
                        if option := _group(part, i, "[", "]"):
                            i = option[1]
                        _spec, i = _token(part, i)
                        if option := _group(part, i, "[", "]"):
                            i = option[1]
                        value, i = _token(part, i)
                        if span.strip().isdigit() and 1 < int(span) <= 100:
                            cell["colspan" if name == "multicolumn" else "rowspan"] = int(span)
                        part = part[: m.start()] + value + part[i:]
                bold = re.search(r"\\(?:textbf|mathbf|bf|bfseries)(?![A-Za-z])", part)
                cell["text"] = self.r.text(part.replace("\x02", "&").replace("\x03", "\\\\"),
                                           notes=False)[:2000]  # fmt: skip
                if bold:
                    cell["bold"] = True
                row.append(cell)
            if any(c["text"] for c in row):
                rows.append(row)
            if len(rows) > 400:
                break
        # The rows above the first rule are the header, unless that rule is far down.
        for row in rows[: first_rule if first_rule and first_rule <= 3 else 0]:
            for cell in row:
                cell["header"] = True
        return rows

    def code(self, body: str) -> None:
        caption = self.caption(body)
        body = re.sub(r"\\(?:caption|label)\s*(?:\[[^\]]*\])?\{(?:[^{}]|\{[^{}]*\})*\}", "", body)
        lines = []
        for line in re.split(r"\n|\\(?=State|For|If|While|Else|End|Return|Require|Ensure)", body):
            line = re.sub(r"^(State|Require|Ensure)\b", "", line.strip())
            line = re.sub(r"^\[[^\]]*\]$", "", line)
            if text := self.r.text(line, notes=False):
                lines.append(text)
        if caption or lines:
            self.items.append(Raw("para", "\n".join([*([caption] if caption else []), *lines])))

    def bibliography(self, body: str) -> None:
        if not any(i.kind == "heading" and i.text.lower() == "references" for i in self.items):
            self.items.append(Raw("heading", "References", 1))
        for key, text in _bibitems(body):
            number = self.r.cites.get(key)
            self.items.append(Raw("reference", self.r.text(text, notes=False)[:4000],
                                  number=number))  # fmt: skip


def _hide_inner(body: str) -> str:
    """Hide the row and column marks of nested environments and groups."""
    out, depth, last = [], 0, 0
    for m in re.finditer(r"\\begin\s*\{[^{}]*\}|\\end\s*\{[^{}]*\}|\\[{}&]|\\\\|[{}&]", body):
        if m[0].startswith("\\begin") or m[0] == "{":
            depth += 1
        elif m[0].startswith("\\end") or m[0] == "}":
            depth -= 1
        elif depth > 0 and m[0] in ("&", "\\\\"):
            out += [body[last : m.start()], "\x02" if m[0] == "&" else "\x03"]
            last = m.end()
    return "".join([*out, body[last:]])


def _bibitems(body: str) -> list[tuple[str, str]]:
    found = []
    marks = list(re.finditer(r"\\bibitem(?![A-Za-z])", body))
    for n, m in enumerate(marks):
        i, end = m.end(), marks[n + 1].start() if n + 1 < len(marks) else len(body)
        if option := _group(body, i, "[", "]"):
            i = option[1]
        if key := _group(body, i):
            text = body[key[1] : end].split("\\end{thebibliography}")[0]
            found.append((key[0].strip(), text))
    return found


def _biblatex(text: str) -> list[tuple[str, str]]:
    found = []
    for entry in re.split(r"\\entry\{", text)[1:]:
        key = entry.split("}", 1)[0]
        family = re.findall(r"family=\{([^{}]*)\}", entry)
        fields = dict(re.findall(r"\\field\{(title|year|journaltitle|booktitle)\}\{([^{}]*)\}",
                                 entry))  # fmt: skip
        parts = [", ".join(family[:6]), *(fields.get(k, "") for k in
                 ("title", "journaltitle", "booktitle", "year"))]  # fmt: skip
        found.append((key, ". ".join(p for p in parts if p)))
    return found


def _bib_file(text: str, wanted: list[str]) -> list[tuple[str, str]]:
    """Enough of a .bib entry to recognise the work, for archives without a .bbl."""
    entries: dict[str, str] = {}
    for m in re.finditer(r"@[A-Za-z]+\s*(?=\{)", text):
        if group := _group(text, m.end()):
            key, _, rest = group[0].partition(",")
            fields: dict[str, str] = {}
            for f in re.finditer(r"([A-Za-z]+)\s*=\s*", rest):
                if f[1].lower() in ("author", "title", "year", "booktitle", "journal"):
                    value = _group(rest, f.end())
                    if value is None:
                        quoted = re.compile(r'"([^"]*)"|(\w+)').match(rest, f.end())
                        value = (quoted[1] or quoted[2] or "", 0) if quoted else None
                    if value:
                        fields.setdefault(f[1].lower(), value[0])
            names = re.split(r"\s+and\s+", fields.get("author", ""))
            author = ", ".join(names[:6]) + (" et al" if len(names) > 6 else "")
            entries[key.strip()] = ". ".join(
                p for p in (author, *(fields.get(k, "") for k in
                            ("title", "booktitle", "journal", "year"))) if p
            )  # fmt: skip
    return [(k, entries[k]) for k in wanted if k in entries]


_PLACE = re.compile(
    r"universi|institut|college|school|department|laborator|research|academy|google|microsoft"
    r"|facebook|deepmind|openai|inc\.|corp|https?:|centre|center|equal contribution",
    re.I,
)


def _authors(reader: _Reader, source: str) -> list[str]:
    source = re.sub(r"\\(?:thanks|footnote|inst|email|orcid\w*|affil\w*|institute|texttt|url)"
                    r"\s*(?:\[[^\]]*\])?\{(?:[^{}]|\{[^{}]*\})*\}", "", source)  # fmt: skip
    source = re.sub(r"(?<!\\)\$[^$]*\$|\\textsuperscript\{[^{}]*\}", "", source)
    names = []
    for group in re.split(r"\\(?:and|AND|And)(?![A-Za-z])", source):
        # The first line of an author block holds the names; the rest is the affiliation.
        line = re.split(r"\\\\|\n\s*\n", group.strip(), maxsplit=1)[0]
        for name in re.split(r",|\band\b|&|\\quad|\\qquad|\s{3,}", line):
            text = re.sub(r"[*†‡§¶\d]+", "", reader.text(name, notes=False)).strip(" ,.")
            text = text.replace("[]", "").strip()
            if (
                re.search(r"\w", text)
                and 3 < len(text) <= 60
                and " " in text
                and "@" not in text
                and not _PLACE.search(text)
            ):
                names.append(text)
    return list(dict.fromkeys(names))[:60]


def read_latex(files: Files) -> RawPaper:
    main = _main(files)
    source = _inline(files, main)
    macros, source = _macros(source)
    for path, data in files.items():
        # Macros kept in local style files; a style the class ships with is not in the archive.
        if (
            path.lower().endswith((".sty", ".cls"))
            and len(data) < 200_000
            and dirname(path) == dirname(main)
        ):
            used = re.search(r"\\(?:usepackage|RequirePackage)(?:\[[^\]]*\])?\{[^{}]*"
                             + re.escape(splitext(path)[0].rsplit("/", 1)[-1]), source)  # fmt: skip
            if used and not re.search(r"cvpr|iccv|eccv|nips|neurips|iclr|icml|acl|natbib|fancyhdr"
                                      r"|aaai|ieee|eso-pic|algorithm|hyperref", path, re.I):  # fmt: skip
                local, _rest = _macros(_uncomment(_decode(data)))
                macros = local | macros
    head, _, body = source.partition("\\begin{document}")
    body = body.split("\\end{document}")[0]
    head, body = _expand(head, macros), _expand(body, macros)
    whole = head + "\n" + body

    theorems = {
        m[1]: m[2] for m in re.finditer(r"\\newtheorem\*?\{(\w+)\}(?:\[\w+\])?\{([^{}]+)\}", head)
    }
    reader = _Reader(files)
    bbl = [_inline(files, p) for p in files if p.lower().endswith(".bbl")]
    own = splitext(main)[0] + ".bbl"
    if own in files:
        bbl = [_inline(files, own)]
    entries = _bibitems(body) or next((e for t in bbl if (e := _bibitems(t) or _biblatex(t))), [])
    inline_bibliography = "\\begin{thebibliography}" in body
    if not entries:
        wanted: list[str] = []
        for m in _CITES.finditer(body):
            i = m.end()
            while option := _group(body, i, "[", "]"):
                i = option[1]
            if group := _group(body, i):
                wanted += [k.strip() for k in group[0].split(",")]
        for path, data in files.items():
            if path.lower().endswith(".bib") and not entries:
                entries = _bib_file(_decode(data), list(dict.fromkeys(wanted)))
    reader.cites = {key: str(n) for n, (key, _text) in enumerate(entries, 1)}

    title = ""
    if found := re.search(r"\\title\s*(?:\[[^\]]*\])?(?=\s*\{)", whole):
        if group := _group(whole, found.end()):
            title = reader.text(group[0], notes=False)
    authors: list[str] = []
    for m in re.finditer(r"\\author\s*(?:\[[^\]]*\])?(?=\s*\{)", whole):
        if group := _group(whole, m.end()):
            authors += _authors(reader, group[0])
    body = re.sub(r"\\(?:title|author|date|affiliation|institute|email|icmltitle|icmlauthor)"
                  r"(?:\[[^\]]*\])?(?=\{)", "\\\\phantom", body)  # fmt: skip

    graphics: tuple[str, ...] = ()
    if found := re.search(r"\\graphicspath\s*(?=\{)", whole):
        if group := _group(whole, found.end()):
            graphics = tuple(re.findall(r"\{([^{}]*)\}", group[0]))[:20]
    by_section = bool(re.search(r"\\numberwithin\{equation\}\{section\}", head))
    walker = _Walker(reader, theorems, by_section)
    walker.graphics = graphics
    walker.walk(body)  # numbers and labels
    walker.end_para()
    reader.notes.clear()
    walker = _Walker(reader, theorems, by_section)
    walker.graphics = graphics
    if entries and not inline_bibliography:
        block = (
            "\\begin{thebibliography}{}"
            + "".join(f"\\bibitem{{{key}}} {text}\n" for key, text in entries)
            + "\\end{thebibliography}"
        )
        spot = re.search(r"\\(?:bibliography(?=\s*\{)|printbibliography)", body)
        # A bibliography often sits before the appendix; keep it there.
        at = spot.start() if spot else len(body)
        body = body[:at] + "\n\n" + block + "\n\n" + body[at:]
    walker.walk(body)
    walker.end_para()
    return RawPaper("latex", title, authors[:60], walker.items)
