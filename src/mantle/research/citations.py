"""Check a quote against its source before a Bot may cite it, and again when it is read (0019 §4)."""

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Literal
from uuid import UUID

from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.research_citations_protocol import (
    FOOTNOTE,
    MAX_MARKS,
    MAX_QUOTE,
    Citation,
    CitationStore,
    Material,
    mark_numbers,
    marks_in,
)
from mantle.substrate.research_refs_protocol import RefEntry, parse_ref

type State = Literal["checked", "changed", "gone"]

INVENTED = re.compile(r"[〔【]\s*(?:引用?|推论?|推断|推测|出处|来源|实测)\s*[:：]?\s*\d*\s*[〕】]")
_PAIR = re.compile(r"(\S+)\s*[=:：]\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(%?)")


class NoSource(LookupError):
    """This project has no such object."""


class NotQuoted(ValueError):
    """The source does not say this. ``near`` is the closest it has."""

    def __init__(self, near: str) -> None:
        super().__init__("quote")
        self.near = near


@dataclass(frozen=True, slots=True)
class Shown:
    citation: Citation
    state: State
    entry: RefEntry | None = None


def find(text: str, quote: str) -> tuple[int, int] | None:
    """Where the quote stands. Line breaks and runs of spaces count as one space."""
    words = quote.split()
    if not words:
        return None
    hit = re.search(r"\s+".join(map(re.escape, words)), text)
    return hit.span() if hit else None


def nearest(text: str, quote: str) -> str:
    """The line most like the quote, so the Bot can copy what is really there."""

    def grams(value: str) -> set[str]:
        flat = "".join(value.split()).lower()
        return {flat[i : i + 3] for i in range(max(1, len(flat) - 2))}

    wanted = grams(quote)
    best, most = "", 0.0
    for line in text.splitlines()[:20_000]:
        share = len(wanted & grams(line[:2000])) / len(wanted)
        if share > most:
            best, most = line.strip(), share
    return best[:400] if most >= 0.4 else ""


def _value(material: Material, quote: str) -> str | None:
    """A number quoted by its name, ``val/mR`` or ``val/mR = 0.412``, as precise as written."""
    name = quote.strip()
    if values := material.values.get(name):
        return f"{name} = {values[0]:.6g}"
    pair = _PAIR.fullmatch(name)
    if pair is None or pair.group(1) not in material.values:
        return None
    key, digits, percent = pair.groups()
    mantissa, _, power = digits.lower().partition("e")
    exact = 10.0 ** (int(power or 0) - len(mantissa.partition(".")[2])) / (100 if percent else 1)
    said = float(digits) / (100 if percent else 1)
    for value in material.values[key]:
        if abs(value - said) <= exact * 0.5 * (1 + 1e-9):
            return f"{key} = {value:.6g}"
    return None


def look(material: Material, anchor: str, quote: str) -> tuple[str, str] | None:
    """The paragraph that has the quote, and the words as they stand there."""
    for name, text in material.parts:
        if anchor in ("", name) and (span := find(text, quote)):
            return name, text[slice(*span)]
    value = _value(material, quote)
    return None if value is None else ("", value)


class Citations:
    def __init__(self, store: CitationStore, clock: Clock, ids: IdSource) -> None:
        self._store = store
        self._clock = clock
        self._ids = ids

    async def quote_object(
        self,
        ctx: TenantContext,
        scope: str,
        bot_id: UUID,
        raw: str,
        quote: str,
        work: UnitOfWork | None = None,
    ) -> Citation:
        ref = parse_ref(raw.strip().removeprefix("[[").removesuffix("]]"))
        (material,) = await self._store.material(ctx, scope, [ref]) if ref else [None]
        if ref is None or material is None:
            raise NoSource
        hit = look(material, ref.anchor, quote)
        if hit is None:
            texts = "\n".join(text for name, text in material.parts if ref.anchor in ("", name))
            names = "\n".join(f"{key} = {v[0]:.6g}" for key, v in material.values.items())
            raise NotQuoted(nearest(texts + "\n" + names, quote))
        anchor, words = hit
        full = material.entry.ref + (f"#{anchor}" if anchor else "")
        return await self._store.keep(
            ctx,
            Citation(self._ids(), scope, bot_id, words[:MAX_QUOTE], self._clock.now(), ref=full),
            work,
        )

    async def quote_file(
        self,
        ctx: TenantContext,
        scope: str,
        bot_id: UUID,
        device: tuple[UUID, str],
        path: str,
        text: str,
        quote: str,
        work: UnitOfWork | None = None,
    ) -> Citation:
        span = find(text, quote)
        if span is None:
            raise NotQuoted(nearest(text, quote))
        return await self._store.keep(
            ctx,
            Citation(
                self._ids(),
                scope,
                bot_id,
                text[slice(*span)][:MAX_QUOTE],
                self._clock.now(),
                device_id=device[0],
                device_name=device[1][:200],
                path=path,
                line=text.count("\n", 0, span[0]) + 1,
                sha256=hashlib.sha256(text.encode()).hexdigest(),
            ),
            work,
            text=text,
        )

    async def without_copy(
        self, ctx: TenantContext, scope: str, numbers: Sequence[int]
    ) -> list[Citation]:
        """Files the server only has a quote of, on devices that are still there."""
        rows = await self._store.numbered(ctx, scope, numbers)
        return [c for c in rows if c.path and c.device_id and not c.kept]

    async def keep_copy(self, ctx: TenantContext, row: Citation, text: str) -> Citation | None:
        """Keep the file as it is now, if it still has the quote. None when it does not."""
        span = find(text, row.quote)
        if span is None:
            return None
        return await self._store.keep(
            ctx,
            replace(
                row,
                checked_at=self._clock.now(),
                line=text.count("\n", 0, span[0]) + 1,
                sha256=hashlib.sha256(text.encode()).hexdigest(),
            ),
            text=text,
        )

    async def copy(self, ctx: TenantContext, scope: str, number: int) -> tuple[Citation, str]:
        return await self._store.copy(ctx, scope, number)

    async def problem(
        self, ctx: TenantContext, scope: str, text: str, work: UnitOfWork | None = None
    ) -> str | None:
        """Why a draft cannot be handed in: every mark in it has to come from ``research.cite``."""
        if invented := INVENTED.search(text):
            return (
                f"The text has the invented mark {invented.group()}. Cite with research.cite and "
                "put the mark it returns after the statement; for your own inference write "
                "[^推论:s3,s5] with the marks it rests on, or say in words that it is inferred."
            )
        for match in FOOTNOTE.finditer(text):
            if mark_numbers(match.group(1)) is None:
                return (
                    f"{match.group()[:80]} is not a mark of research.cite. Write no footnotes of "
                    "your own; the list of sources is made from the marks."
                )
        numbers = marks_in(text)
        known: set[int] = set()
        for i in range(0, len(numbers), MAX_MARKS):
            rows = await self._store.numbered(ctx, scope, numbers[i : i + MAX_MARKS], work)
            known.update(c.number for c in rows)
        if missing := [n for n in numbers if n not in known]:
            named = ", ".join(f"[^s{n}]" for n in missing[:8])
            return f"No source of this project has the mark {named}. Get marks from research.cite."
        return None

    async def show(self, ctx: TenantContext, scope: str, numbers: Sequence[int]) -> list[Shown]:
        """Compare with what the server has now. A file on a device is not read for this."""
        rows = await self._store.numbered(ctx, scope, numbers)
        refs = {c.ref: ref for c in rows if c.ref and (ref := parse_ref(c.ref))}
        found = await self._store.material(ctx, scope, list(refs.values())) if refs else []
        now = dict(zip(refs, found, strict=True))
        shown: list[Shown] = []
        for c in rows:
            if not c.ref:
                shown.append(Shown(c, "checked" if c.device_id or c.kept else "gone"))
            elif (material := now.get(c.ref)) is None:
                shown.append(Shown(c, "gone"))
            else:
                same = look(material, refs[c.ref].anchor, c.quote) is not None
                shown.append(Shown(c, "checked" if same else "changed", material.entry))
        return shown
