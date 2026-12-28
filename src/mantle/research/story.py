"""What one variant is about: expected and found, the probes of its idea, its core code (0025).

Everything here is put together from what the training code logged and what was written before it
ran. Nothing knows what a metric or a probe means.
"""

import difflib
import math
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from mantle.core.redaction import redact_text
from mantle.core.tenancy import TenantContext
from mantle.substrate.research_protocol import Variant, analysis_gaps
from mantle.substrate.research_records_protocol import ExpRecordStore

from .boards import Boards
from .expectations import full, judge, verdict
from .metric_names import match, value_of
from .noise import same_step, usual_steps
from .records import grade

PROBE, CORE = "probe/", "core/code"
"""Where the SDK puts the tables of a probe and the source it was told to keep."""
MAX_LINES = 400
type Curves = Mapping[str, Sequence[tuple[int, float]]]


def _table(payload: Mapping[str, Any]) -> tuple[list[str], list[list[Any]]]:
    return [str(c) for c in payload.get("columns", [])], [list(r) for r in payload.get("rows", [])]


def code_of(payload: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """The kept pieces of source by name: one row of the table is one line of code."""
    found: dict[str, dict[str, Any]] = {}
    if payload is None:
        return found
    columns, rows = _table(payload)
    if columns != ["name", "what", "file", "line", "text"]:
        return found
    for name, what, file, line, text in rows:
        piece = found.setdefault(
            str(name), {"name": name, "what": what, "file": file, "line": line, "lines": []}
        )
        if len(piece["lines"]) < MAX_LINES:
            piece["lines"].append(str(text or ""))
    for piece in found.values():
        # As one text, so that a secret written over several lines is still seen.
        piece["lines"] = redact_text("\n".join(piece["lines"])).split("\n")
    return found


def code_diff(mine: list[str], before: list[str] | None) -> list[list[str]]:
    """``[mark, line]`` with ``+``, ``-`` or a blank; no marks without a version before."""
    if before is None:
        return [[" ", line] for line in mine]
    return [
        [row[0], row[2:]] for row in difflib.ndiff(before, mine) if row[:1] in "+- " and row[:1]
    ]


class Story:
    def __init__(self, boards: Boards, records: ExpRecordStore) -> None:
        self.boards, self.records = boards, records

    async def _spec(self, ctx: TenantContext, scope: str, variant: Variant) -> dict[str, Any]:
        from .records import merge_spec

        found = [
            await self.records.get(ctx, scope, "project", None),
            await self.records.get(ctx, scope, "idea", variant.idea_id),
            await self.records.get(ctx, scope, "variant", variant.id),
        ]
        return merge_spec(*(dict(r.spec) if r else {} for r in found))

    async def of(self, ctx: TenantContext, variant_id: UUID) -> dict[str, Any]:
        boards = self.boards
        variant = await boards.archive.store.get_variant(ctx, variant_id)
        scope = (await boards.archive.store.get_idea(ctx, variant.idea_id)).scope_id
        spec = await self._spec(ctx, scope, variant)
        record = await self.records.get(ctx, scope, "variant", variant.id)
        notes: dict[str, Any] = dict(record.notes) if record else {}
        run = await boards.store.latest_run(ctx, scope, variant.id)
        parent = variant.parent_id
        above = await boards.store.latest_run(ctx, scope, parent) if parent else None

        wanted = wanted_of(notes, spec)
        logged = [k.key for k in await boards.experiments.keys(ctx, run)] if run else []
        names = {w["key"]: match(w["key"], logged) or w["key"] for w in wanted}
        main = match(str(spec.get("primary") or ""), logged)
        keys = list(dict.fromkeys([*names.values(), *([main] if main else [])]))
        lines = await boards.curves(ctx, [r for r in (run, above) if r], keys) if keys else {}
        mine: Curves = lines.get(run, {}) if run else {}
        theirs: Curves = lines.get(above, {}) if above else {}
        goals = {str(m["key"]): str(m.get("goal", "max")) for m in spec["metrics"]}
        at = _best_step(mine.get(main or "", ()), goals.get(str(spec.get("primary"))) == "min")
        baselines = {b.code: b for b in await boards.findings.baselines(ctx, scope)}
        usual = usual_steps(lines.values())

        judged = []
        for want in wanted:
            key = names[want["key"]]
            lower = goals.get(want["key"], "min" if "loss" in key.lower() else "max") == "min"
            line = mine.get(key, ())
            value = _at(line, at)
            moved: dict[str, Any] | None = None
            against = str(want.get("against") or "parent")
            if against == "parent":
                pair = same_step(line, theirs.get(key, ()))
                if pair:
                    moved = _moved(float(pair["delta"]), float(pair["against"]), lower, usual, key)
            elif against in baselines and value is not None:
                base = value_of(baselines[against].metrics, want["key"])
                if isinstance(base, int | float) and not isinstance(base, bool):
                    moved = _moved(value - base, float(base), lower, usual, key)
            judged.append({**judge(want, value, moved), "metric": key, "against": against})

        probes, core = list[dict[str, Any]](), list[dict[str, Any]]()
        if run and boards.results:
            there = [str(r["key"]) for r in await boards.results.catalog(ctx, scope)]
            tables = [k for k in there if k.startswith(PROBE) or k == CORE][:200]
            rows = await boards.results.for_runs(
                ctx, scope, [r for r in (run, above) if r], tables
            ) if tables else []  # fmt: skip
            last = {(r.run_id, r.key): r for r in rows}
            before = {k: _table(r.payload)[1] for (owner, k), r in last.items() if owner == above}
            for (owner, key), row in sorted(last.items(), key=lambda i: i[0][1]):
                if owner == run and key != CORE:
                    columns, cells = _table(row.payload)
                    _, name, kind = key.split("/", 2) if key.count("/") > 1 else ("", key, "")
                    probes.append(
                        {
                            "name": name,
                            "kind": kind,
                            "step": row.at.get("step"),
                            "columns": columns,
                            "rows": cells[:60],
                            "before": before.get(key, [])[:60],
                            "meta": row.payload.get("meta") or {},
                        }
                    )
            now = code_of(last[run, CORE].payload if (run, CORE) in last else None)
            old = code_of(last[above, CORE].payload if above and (above, CORE) in last else None)
            core = [
                {
                    **{k: piece[k] for k in ("name", "what", "file", "line")},
                    "compared": name in old,
                    "lines": code_diff(piece["lines"], old[name]["lines"] if name in old else None),
                }
                for name, piece in now.items()
            ]
        missing = [
            label
            for label, there_is in (
                (
                    "expect",
                    parent is None or bool(notes.get("expect")),
                ),  # A control predicts nothing.
                ("core", bool(core)),
                ("probe", bool(probes)),
                ("analysis", bool(notes.get("analysis"))),
                ("decision", bool(notes.get("decision"))),
            )
            if not there_is
        ]
        return {
            "variant_id": str(variant.id),
            "run_id": str(run) if run else None,
            "step": at,
            "version": record.version if record else None,
            "hypothesis": notes.get("hypothesis", ""),
            "analysis": notes.get("analysis", ""),
            "decision": notes.get("decision"),
            "late": notes.get("expect_late", False),
            "expect": judged,
            "verdict": verdict(judged),
            "probes": probes,
            "core": core,
            "missing": missing,
            "gaps": analysis_gaps(str(notes["analysis"])) if notes.get("analysis") else [],
        }


def wanted_of(notes: Mapping[str, Any], spec: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The expectations of the variant, and the bounds the project sets for every variant."""
    own = {key: full(key, said) for key, said in (notes.get("expect") or {}).items()}
    for metric in spec.get("metrics", []):
        bounds = {k: metric[k] for k in ("min", "max") if metric.get(k) is not None}
        key = match(metric["key"], own)
        rest = {k: metric[k] for k in ("label",) if metric.get(k)}
        if "tier" in metric:
            rest["role"] = metric["tier"]
        if key:
            own[key] = {**rest, **bounds, **own[key]}
        elif bounds:
            own[metric["key"]] = {
                "key": metric["key"], **rest, **bounds,
                "why": metric.get("why") or "", "project": True,
            }  # fmt: skip
    order = {"main": 0, "target": 1, "locate": 2, "guard": 3}
    return sorted(own.values(), key=lambda w: order.get(w.get("role", ""), 1))


def _best_step(line: Sequence[tuple[int, float]], lower: bool) -> int | None:
    good = [p for p in line if math.isfinite(p[1])]
    if not good:
        return None
    return (min if lower else max)(good, key=lambda p: p[1])[0]


def _at(line: Sequence[tuple[int, float]], step: int | None) -> float | None:
    """The value where the main metric was best, so that all are read from one checkpoint."""
    if not line:
        return None
    return dict(line).get(step, line[-1][1]) if step is not None else line[-1][1]


def _moved(
    delta: float, base: float, lower: bool, usual: Mapping[str, float], key: str
) -> dict[str, Any]:
    good = -delta if lower else delta
    return {"delta": round(delta, 6), "base": base, **grade(good, base, {}, usual.get(key))}
