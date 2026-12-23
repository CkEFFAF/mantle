"""Variables inside running text (m33 §4.1): "gi" with a lowered i becomes ``$g_{i}$``.

The PDF keeps the size, the baseline and the font of every letter, which is enough to see what is a
subscript and what is a symbol. No model runs here; what is not clear stays ordinary text.
"""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, replace

OPEN, CLOSE = "\ue000", "\ue001"
"""Stand for the dollar signs until the text is stored; a real dollar must not open a formula."""

_MATH = re.compile(
    r"CMMI|CMSY|CMEX|MSBM|MSAM|CMBSY|CMMIB|Math|EUFM|EUSM|RSFS|LMMath|MTMI|MTSY|MnSymbol|[tp]xmi|[tp]xsy",
    re.I,
)
_ITALIC = re.compile(r"CMMI|Ital|Obli|-It\b|CMMIB|MTMI|[tp]xmi", re.I)
_SCRIPT = re.compile(r"CMSY|CMBSY|EUSM|RSFS|MTSY|MnSymbol|[tp]xsy", re.I)
_BLACKBOARD = re.compile(r"MSBM|bbm|bbold|dsfont", re.I)
_BOLD = re.compile(r"CMMIB|CMBSY|CMBX|Bold|-Medi", re.I)
_NAMES = {
    "→": r"\to ", "←": r"\leftarrow ", "↔": r"\leftrightarrow ", "⇒": r"\Rightarrow ",
    "−": "-", "–": "-", "∗": "*", "·": r"\cdot ", "×": r"\times ", "±": r"\pm ", "∈": r"\in ",
    "∉": r"\notin ", "⊂": r"\subset ", "⊆": r"\subseteq ", "∪": r"\cup ", "∩": r"\cap ",
    "≤": r"\le ", "≥": r"\ge ", "≠": r"\ne ", "≈": r"\approx ", "∼": r"\sim ", "∞": r"\infty ",
    "∥": r"\|", "∅": r"\emptyset ", "∇": r"\nabla ", "∂": r"\partial ", "∑": r"\sum ",
    "∏": r"\prod ", "∫": r"\int ", "∀": r"\forall ", "∃": r"\exists ", "⊤": r"\top ", "⊥": r"\perp ",
    "⊙": r"\odot ", "⊕": r"\oplus ", "⊗": r"\otimes ", "⋆": r"\star ", "′": "'", "∆": r"\Delta ", "∶": ":", "ℓ": r"\ell ",
    "…": r"\dots ", "{": r"\{", "}": r"\}", "%": r"\%", "#": r"\#", "&": r"\&",
}  # fmt: skip
_PLAIN = re.compile(r"[A-Za-z0-9+\-=<>/|*'!()\[\],.:;]")
_GREEK = re.compile(r"[Α-Ωα-ωϑϕϖϱϵ]")
_ACCENTS = {
    "ˆ": "hat", "^": "hat", "˜": "tilde", "~": "tilde", "¯": "bar", "ˉ": "bar", "˙": "dot",
    "¨": "ddot", "ˇ": "check", "˘": "breve", "\u20d7": "vec",
}  # fmt: skip
_LARGE = {"P": "∑", "X": "∑", "Q": "∏", "Y": "∏", "R": "∫", "Z": "∫", "p": "√", "q": "√", "r": "√"}
"""TeX's font of large signs has them where other fonts have letters."""
_BARS = {"k": "∥", "j": "|"}
_LATIN = re.compile(rf"{OPEN}([ei]){CLOSE}\.{OPEN}([ge]){CLOSE}")  # "e.g." set as if it were math.
_JOINS = set("+-−=<>≤≥≠≈∼∈∉→←×·∗|/⊂⊆∪∩")


@dataclass(slots=True)
class Glyph:
    c: str
    left: float
    right: float
    base: float  # The baseline, measured downwards.
    size: float
    font: str
    accent: str = ""


@dataclass(slots=True)
class _Atom:
    """A symbol with its scripts, ``tex`` empty for a piece of ordinary text."""

    text: str
    tex: str
    gap: bool  # A space comes before it.
    joins: bool = False


def _letter(g: Glyph) -> str | None:
    """One character as LaTeX, or nothing when the renderer may not know it."""
    tex = _bare_letter(g)
    return rf"\{_ACCENTS[g.accent]}{{{tex}}}" if tex and g.accent else tex


def _real(g: Glyph) -> Glyph:
    font = g.font.upper()
    signs = _LARGE if "CMEX" in font else _BARS if "CMSY" in font or "CMBSY" in font else {}
    return replace(g, c=signs[g.c]) if g.c in signs else g


def _accented(glyphs: list[Glyph]) -> list[Glyph]:
    """TeX prints the hat of a variable as a letter of its own, on top of the one it belongs to."""
    out: list[Glyph] = []
    waiting: Glyph | None = None  # A hat that came before its letter.
    for g in glyphs:
        if g.c in _ACCENTS:
            if out and not out[-1].accent and _symbol(out[-1]) and _over(g, out[-1]):
                out[-1] = replace(out[-1], accent=g.c)
                continue
            if waiting is None:
                waiting = g
                continue
        if waiting is not None:
            if _symbol(g) and _over(waiting, g):
                g = replace(g, accent=waiting.c)
            else:
                out.append(waiting)
            waiting = None
        out.append(g)
    return [*out, waiting] if waiting is not None else out


def _over(accent: Glyph, g: Glyph) -> bool:
    return g.left - 0.1 * g.size <= (accent.left + accent.right) / 2 <= g.right + 0.1 * g.size


def _bare_letter(g: Glyph) -> str | None:
    c = "μ" if g.c == "µ" else g.c
    c = unicodedata.normalize("NFKC", g.c) if "\U0001d400" <= c <= "\U0001d7ff" else c
    if c in _NAMES:
        return _NAMES[c]
    if len(c) != 1 or not (_PLAIN.fullmatch(c) or _GREEK.fullmatch(c)):
        return None
    if _BLACKBOARD.search(g.font) and c.isalpha():
        return rf"\mathbb{{{c}}}"
    if _SCRIPT.search(g.font) and c.isalpha() and c.isupper():
        return rf"\mathcal{{{c}}}"
    if _BOLD.search(g.font) and c.isalpha():
        return rf"\boldsymbol{{{c}}}"
    return c


def _run(glyphs: list[Glyph]) -> str | None:
    """Letters set upright together are a word ("max", "KL"); the rest are separate symbols."""
    if any(g.size < 0.86 * glyphs[0].size for g in glyphs):
        return _nested(glyphs)
    parts = [_letter(g) for g in glyphs]
    if any(p is None for p in parts):
        return None
    word = "".join(g.c for g in glyphs)
    if len(word) > 1 and word.isascii() and word.isalpha():
        if not any(_ITALIC.search(g.font) or _SCRIPT.search(g.font) for g in glyphs):
            return rf"\mathrm{{{word}}}"
    return "".join(p for p in parts if p).strip()


def _nested(glyphs: list[Glyph]) -> str | None:
    """Scripts that carry scripts of their own, as the t of a lowered "st"."""
    first, out, n = glyphs[0], "", 0
    while n < len(glyphs):
        small = glyphs[n].size < 0.86 * first.size
        end = n
        while end < len(glyphs) and (glyphs[end].size < 0.86 * first.size) == small:
            end += 1
        tex = _run(glyphs[n:end])
        if tex is None:
            return None
        sign = "^" if glyphs[n].base < first.base else "_"
        out += f"{sign}{{{tex}}}" if small else tex
        n = end
    return out


def _symbol(g: Glyph) -> bool:
    c = unicodedata.normalize("NFKC", g.c)
    return "\U0001d400" <= g.c <= "\U0001d7ff" or (
        bool(_MATH.search(g.font)) and (c.isalpha() or _GREEK.fullmatch(c) is not None)
    )


def _place(g: Glyph, base: float, size: float) -> str:
    if g.size > 0.86 * size:
        return "base"
    drop = (g.base - base) / size
    return "sub" if drop > 0.06 else "sup" if drop < -0.2 else "base"


def mark(glyphs: list[Glyph], plain: str) -> str:
    """The line with its variables between ``OPEN`` and ``CLOSE``, or ``plain`` unchanged."""
    glyphs = _accented([_real(g) for g in glyphs])
    letters = [g for g in glyphs if g.c.isalnum()]
    if not letters:
        return plain
    # The largest size in real use: a displayed line can hold more small letters than full ones.
    sizes = Counter(g.size for g in letters)
    size = max(x for x, n in sizes.items() if n >= 0.15 * len(letters))
    bases = sorted(g.base for g in letters if g.size == size)
    base = bases[len(bases) // 2]
    if not size:
        return plain
    atoms: list[_Atom] = []
    i = 0
    while i < len(glyphs):
        g = glyphs[i]
        gap = i > 0 and g.left - glyphs[i - 1].right > 0.13 * max(g.size, glyphs[i - 1].size, 5)
        where = _place(g, base, size)
        end = i + 1
        # The body: one symbol, or a run of upright letters that a script follows directly.
        if where == "base" and g.c.isalpha() and not _symbol(g):
            while (
                end < len(glyphs) and _follows(glyphs, end, base, size) and not _symbol(glyphs[end])
            ):
                end += 1
        elif where == "base" and g.c.isdigit():
            while end < len(glyphs) and _follows(glyphs, end, base, size, digits=True):
                end += 1
        body, stop = glyphs[i:end], end
        side: dict[str, list[Glyph]] = {"sub": [], "sup": []}
        if where == "base" and (g.c.isalnum() or g.c in ")]|}∑∏∫∆"):
            last = ""
            while stop < len(glyphs):
                n = glyphs[stop]
                kind = _place(n, base, size)
                if kind == "base" and last and n.size < 0.6 * size:
                    kind = last  # The prime on a subscript.
                if kind == "base" or n.left - glyphs[stop - 1].right > 0.35 * size:
                    break
                side[kind].append(n)
                last = kind
                stop += 1
        atoms.append(_atom(body, side, gap))
        if not atoms[-1].tex and stop > end:
            # Not a variable after all: a footnote mark on a word, or a letter nobody can name.
            atoms[-1].text += "".join(x.c for x in glyphs[end:stop])
        i = stop
    if not any(a.tex and not a.joins for a in atoms):
        return plain
    return _LATIN.sub(r"\1.\2", _write(atoms))


def _follows(
    glyphs: list[Glyph], n: int, base: float, size: float, *, digits: bool = False
) -> bool:
    g = glyphs[n]
    return (
        (g.c.isdigit() if digits else g.c.isalpha())
        and _place(g, base, size) == "base"
        and g.left - glyphs[n - 1].right <= 0.13 * max(g.size, glyphs[n - 1].size, 5)
    )


def _atom(body: list[Glyph], side: dict[str, list[Glyph]], gap: bool) -> _Atom:
    text = "".join(g.c for g in body)
    scripted = bool(side["sub"] or side["sup"])
    symbol = _symbol(body[0])
    if len(body) == 1 and not scripted and not symbol:
        tex = _letter(body[0]) if text in _JOINS else None
        return _Atom(text, tex or "", gap, joins=True)
    if text[0].isdigit():  # "10" with a raised "-9" is a power; with a raised "4" it is a note.
        power = bool(side["sup"]) and side["sup"][0].c in "-−–"
        if not power:
            return _Atom(text, "", gap)
    # A long word with a raised digit carries a footnote mark, not an exponent.
    elif not symbol and (
        not scripted or len(body) > 10 or (len(body) > 1 and (not side["sub"] or side["sup"]))
    ):
        return _Atom(text, "", gap)
    elif (
        not symbol
        and not side["sub"]
        and all(g.c.isdigit() or g.c in "*†‡§,∗" for g in side["sup"])
    ):
        if not _ITALIC.search(body[0].font):
            return _Atom(text, "", gap)
    tex = _run(body)
    for key, sign in (("sub", "_"), ("sup", "^")):
        if tex and side[key]:
            script = _run(side[key])
            tex = f"{tex}{sign}{{{script}}}" if script else None
    return _Atom(text, tex or "", gap)


def _write(atoms: list[_Atom]) -> str:
    out, open_ = "", False
    for n, a in enumerate(atoms):
        after = atoms[n + 1] if n + 1 < len(atoms) else None
        # An operator joins a formula only between two symbols set close to it.
        inside = bool(a.tex) and (
            not a.joins or (open_ and after is not None and bool(after.tex) and not after.joins)
        )
        if inside and open_ and a.gap and not a.joins and not atoms[n - 1].joins:
            out, open_ = out + CLOSE, False
        if not inside and open_:
            out, open_ = out + CLOSE, False
        if a.gap and out and not open_:
            out += " "
        if inside and not open_:
            out, open_ = out + OPEN, True
        if inside:
            out += a.tex
        else:
            out += a.text
    return out + CLOSE if open_ else out


def stored(text: str) -> str:
    """The text as it is kept: formulas between dollars, a dollar of the author's escaped."""
    return text.replace("$", "\\$").replace(OPEN, "$").replace(CLOSE, "$")


def bare(text: str) -> str:
    return text.replace(OPEN, "").replace(CLOSE, "")
