"""One archive entry in full, for the bot that is to revise it (0023 §4).

Secrets are taken out as everywhere; the text is the owner's own and stays outside text to the
bot. Ids and versions come with it, because every suggestion names the version it was read at.
"""

import json
import re
from typing import Any
from uuid import UUID

from mantle.core.redaction import redact_text
from mantle.core.tenancy import TenantContext
from mantle.research.board_query import catalog
from mantle.research.boards import Boards
from mantle.research.expectations import NAMES
from mantle.research.story import Story
from mantle.substrate.research_boards_protocol import BoardNotFound
from mantle.substrate.research_citations_protocol import CitationStore
from mantle.substrate.research_events_protocol import EventStore
from mantle.substrate.research_findings_protocol import FindingNotFound
from mantle.substrate.research_protocol import Idea, ResearchNotFound, Variant
from mantle.substrate.research_refs_protocol import REF_KINDS, Ref, RefKind, parse_ref
from mantle.substrate.research_runs_protocol import RunNotFound

MAX_READ = 40_000
_CODE = re.compile(r"([FCBDMTG])-?0*([1-9]\d{0,9})", re.IGNORECASE)
_LISTED: tuple[RefKind, ...] = ("idea", "finding", "claim", "doc", "baseline", "board")
_HOW = """How a board is written: {"widgets":[...]}, 1 to 16 widgets. Best is type "query":
{"type":"query","title":"...","view":"table|line|bar|scatter|heatmap|tile|text",
 "select":{"idea":"slug"} for all its variants, or {"rows":[{"variant":"idea/variant","label":"..."},
   {"run":"ID"},{"baseline":"B-01"}]}, with "runs":"latest|all",
 "metrics":["val/mR@50","val/*"], "point":{"mode":"series|last|best|at","axis":"epoch","value":20,
   "by":"val/mR@50","goal":"max|min"},
 "transforms":[{"op":"delta|ratio","ref":"first|parent"},{"op":"aggregate","fn":["mean","std"]},
   {"op":"sort","by":"val/mR@50","desc":true},{"op":"top","n":5}]}
A line view needs point.mode "series". Leave out what is not needed."""

_NOTHING = """There is nothing to draw yet, so a board would stay empty. Register the results first:
- Numbers from a paper, a document or an earlier evaluation: research.baseline.register with source
  "reported", one call for each method, and in citation where they are written, such as [[D-03]]
  or the log file. The owner accepts them before they can be used as rows.
- Runs of this project: load what they wrote, on their device, with
  mantle device sdk import FILE --run RUN_ID --step epoch
Say what you registered and that the board follows once it is accepted."""


def story_text(story: dict[str, Any]) -> list[str]:
    """Expected against found, the probes and the core code, for the bot that is to judge them."""

    def number(value: object) -> str:
        return f"{value:.4g}" if isinstance(value, int | float) else str(value)

    def expected(row: dict[str, Any]) -> str:
        want = ", ".join(
            [
                *([str(row["dir"])] if row.get("dir") else []),
                *([f">= {row['min']:g}"] if row.get("min") is not None else []),
                *([f"<= {row['max']:g}"] if row.get("max") is not None else []),
            ]
        )
        moved = row.get("moved")
        found = f"now {number(row['value'])}" if row["value"] is not None else "no value"
        if moved:
            found += f", {moved['delta']:+.4g} against {row['against']} ({moved['label']})"
        why = f"; {row['why']}" if row.get("why") else ""
        return (
            f"- [{NAMES[row['state']]}] {row.get('role', 'target')} {row['metric']}: "
            f"{want} → {found}{why}"
        )

    out = [
        f"--- expected and found (values at step {story['step']})\n"
        + ("\n".join(expected(r) for r in story["expect"]) or "nothing was written before it ran")
        + ("\nWritten after a run had started, so it is no prediction." if story["late"] else "")
    ]
    for probe in story["probes"]:
        out.append(
            f"--- probe {probe['name']} · {probe['kind']} at {probe['step']}\n"
            + "\n".join(
                "\t".join(number(c) for c in row) for row in [probe["columns"], *probe["rows"][:30]]
            )
        )
    for piece in story["core"]:
        out.append(
            f"--- core code {piece['name']} ({piece['file']}:{piece['line']}) {piece['what']}\n"
            + "\n".join(mark + line for mark, line in piece["lines"][:160])
        )
    decision = story["decision"] or {}
    out.append(
        f"--- analysis\n{story['analysis'] or '(empty)'}\n--- decision\n"
        f"{decision.get('do', '(none)')} {decision.get('why', '')}"
    )
    if story["missing"]:
        out.append("--- still missing\n" + ", ".join(story["missing"]))
    return out


class ResearchReading:
    def __init__(
        self,
        boards: Boards,
        texts: CitationStore,
        events: EventStore | None = None,
        story: Story | None = None,
    ) -> None:
        self._boards, self._texts, self._events = boards, texts, events
        self._story = story

    async def read(self, ctx: TenantContext, scope: str, raw: str) -> str:
        name = raw.strip().removeprefix("[[").removesuffix("]]")
        try:
            text = await (
                self._all_boards(ctx, scope) if name == "boards" else self._one(ctx, scope, name)
            )
        except ResearchNotFound:
            meant = await self._meant(ctx, scope, name)
            if meant is None:
                raise
            text = await self._one(ctx, scope, meant)
        clean = redact_text(text)
        if len(clean) <= MAX_READ:
            return clean
        return clean[:MAX_READ] + f"\n[cut: {len(clean) - MAX_READ} more characters]"

    async def _meant(self, ctx: TenantContext, scope: str, name: str) -> str | None:
        """What a near miss stands for: ``d-3`` for D-03, or an id where a ref belongs."""
        if code := _CODE.fullmatch(name):
            ref = f"{code[1].upper()}-{int(code[2]):02d}"
            return ref if ref != name else None
        try:
            key = UUID(name)
        except ValueError:
            return None
        found = await self._texts.material(ctx, scope, [Ref(name, k, key) for k in REF_KINDS])
        return next((row.entry.ref for row in found if row is not None), None)

    async def missing(self, ctx: TenantContext, scope: str, raw: str) -> str:
        """Why nothing was read, with the refs that would work. No titles: refs are enough."""
        there = await self._texts.listed(ctx, scope, _LISTED)
        return (
            f"This project has no entry {json.dumps(raw[:80], ensure_ascii=False)}. "
            f"What can be read: {', '.join(['boards', *there])}. "
            "research.search finds an entry by its words."
        )

    async def _all_boards(self, ctx: TenantContext, scope: str) -> str:
        rows = await self._boards.store.boards(ctx, scope)
        found = await catalog(self._boards, self._boards.results, ctx, scope)
        baselines = await self._boards.findings.baselines(ctx, scope)
        listed = [f"- {b.name}: board:{b.id}, version {b.version}" for b in rows]
        return "\n".join(
            [
                "Boards:",
                *(listed or ["none yet"]),
                "",
                "Baselines, to use as rows:",
                *(
                    f"- {b.code} {b.method} ({b.source}, {b.eval_set}): "
                    + json.dumps(dict(b.metrics), ensure_ascii=False)[:600]
                    for b in baselines
                ),
                *([] if baselines else ["none yet"]),
                "",
                "What the runs of this project have logged:",
                json.dumps(found, ensure_ascii=False, default=str)[:12_000],
                *([] if baselines or found["metrics"] or found["results"] else ["", _NOTHING]),
                "",
                _HOW,
            ]
        )

    async def _one(self, ctx: TenantContext, scope: str, name: str) -> str:
        ref = parse_ref(name)
        if ref is None:
            raise ResearchNotFound
        if ref.kind == "board":
            if ref.id is None:
                raise ResearchNotFound
            try:
                board = await self._boards.store.get_board(ctx, ref.id)
            except BoardNotFound:
                raise ResearchNotFound from None
            if board.scope_id != scope:
                raise ResearchNotFound
            head = f"Board {board.name}\nid {board.id}, version {board.version}\n\n"
            return head + json.dumps(board.definition, ensure_ascii=False, indent=1)
        if ref.kind == "run" and ref.id is not None:
            return await self._run(ctx, scope, ref.id)
        if ref.kind in ("idea", "variant"):
            idea, variant = await self._boards.archive.resolve(ctx, name, scope)
            return (
                await self._variant(ctx, idea, variant) if variant else await self._idea(ctx, idea)
            )
        (found,) = await self._texts.material(ctx, scope, [ref])
        if found is None:
            raise ResearchNotFound
        head = f"{found.entry.ref} {found.entry.title}\nid {found.entry.id}"
        if ref.kind in ("finding", "claim"):
            head += await self._state(ctx, ref.kind, found.entry.id)
        elif ref.kind == "doc":
            head += (
                "\nTo revise it hand in the whole new text with research.doc.draft and "
                f"updates={found.entry.ref}."
            )
        # The first part repeats the title.
        texts = [text for _, text in found.parts[1 if ref.kind != "paper" else 0 :]]
        return "\n\n".join([head, *texts])

    async def _run(self, ctx: TenantContext, scope: str, key: UUID) -> str:
        """What a run logged, so that nobody has to look for the files again."""
        b = self._boards
        try:
            info = await b.runs.get(ctx, key)
        except RunNotFound:
            raise ResearchNotFound from None
        run = await b.experiments.get(ctx, key)
        if run is None or info.variant_id is None:
            raise ResearchNotFound
        variant = await b.archive.store.get_variant(ctx, info.variant_id)
        idea = await b.archive.store.get_idea(ctx, variant.idea_id)
        if idea.scope_id != scope:
            raise ResearchNotFound
        keys = await b.experiments.keys(ctx, key)
        head = (
            f"Run run:{key} of {idea.slug}/{variant.slug}: {run.name}\n"
            f"{info.end_reason or run.status}"
            + (f" ({info.end_note})" if info.end_note else "")
            + f", config {json.dumps(run.config, ensure_ascii=False)[:2000]}"
        )
        if not keys:
            return head + "\n\nIts script logged no metrics."
        best = [
            f"- {k.key}: last {k.last_value:g} at {k.last_step}, max {k.max_value:g} at "
            f"{k.max_step}, min {k.min_value:g} at {k.min_step}, {k.points} points"
            for k in keys[:60]
        ]
        names = [k.key for k in keys[:12]]
        lines = await b.experiments.series(ctx, key, names, 40)
        at = {name: {p.step: p.value for p in lines.get(name, [])} for name in names}
        steps = sorted({step for row in at.values() for step in row})
        if len(steps) > 60:
            steps = [*steps[:: len(steps) // 50], steps[-1]]
        table = [
            "\t".join(["step", *names]),
            *(
                "\t".join([str(s), *(f"{at[n][s]:g}" if s in at[n] else "" for n in names)])
                for s in dict.fromkeys(steps)
            ),
        ]
        said = await self._events.events(ctx, run_id=key, limit=300) if self._events else []
        return "\n\n".join(
            [
                head,
                "--- metrics\n" + "\n".join(best),
                "--- by step\n" + "\n".join(table),
                f"--- events ({len(said)})\n"
                + (
                    "\n".join(
                        f"- {e.kind.removeprefix('exp.run.')} "
                        + json.dumps(dict(e.payload), ensure_ascii=False)[:300]
                        for e in said[-60:]
                    )
                    or "none"
                ),
            ]
        )

    async def _state(self, ctx: TenantContext, kind: str, key: UUID) -> str:
        store = self._boards.findings
        try:
            if kind == "finding":
                row = await store.get_finding(ctx, key)
                return f", version {row.version}, {row.kind}, {row.status}"
            claim = await store.get_claim(ctx, key)
        except FindingNotFound:
            raise ResearchNotFound from None
        return (
            f", version {claim.version}, {claim.status}\n"
            f"paper {claim.paper_id}{'#' + claim.anchor if claim.anchor else ''}"
        )

    async def _idea(self, ctx: TenantContext, idea: Idea) -> str:
        rows = await self._boards.archive.store.variants(ctx, idea.id)
        return "\n\n".join(
            [
                f"Idea {idea.slug}: {idea.title}\nid {idea.id}, version {idea.version}, "
                f"{idea.status}, tags {', '.join(idea.tags) or 'none'}",
                f"--- origin\n{idea.origin or '(empty)'}",
                f"--- conclusion\n{idea.conclusion or '(empty)'}",
                "--- variants\n"
                + (
                    "\n".join(
                        f"- {idea.slug}/{v.slug}: {v.title}, {v.status}, id {v.id}" for v in rows
                    )
                    or "none"
                ),
            ]
        )

    async def _variant(self, ctx: TenantContext, idea: Idea, variant: Variant) -> str:
        runs = await self._boards.runs.for_variant(ctx, variant.id)
        return "\n\n".join(
            [
                f"Variant {idea.slug}/{variant.slug}: {variant.title}\nid {variant.id}, version "
                f"{variant.version}, {variant.status}, idea id {idea.id}, parent id "
                f"{variant.parent_id or 'none'}",
                f"--- change_summary\n{variant.change_summary or '(empty)'}",
                f"--- result_summary\n{variant.result_summary or '(empty)'}",
                "--- config\n" + json.dumps(dict(variant.config), ensure_ascii=False)[:6000],
                "--- code\n"
                + (
                    "\n".join(
                        f"- {c.get('path')} at {str(c.get('commit'))[:12]}"
                        for c in variant.code_refs
                    )
                    or "none"
                ),
                "--- runs\n" + ("\n".join(f"- run:{r.experiment_id}" for r in runs) or "none"),
                *(story_text(await self._story.of(ctx, variant.id)) if self._story else ()),
            ]
        )
