"""The weekly report (0027): the server picks and measures, several bots say what it means.

What is worth a reader's time is decided by rules here, so that an experiment without a gain,
a finding or a direction never reaches the report. The bots write short texts and the plan of a
figure; every number comes from the training's own log, and a text that quotes another one is
sent back.
"""

import math
import re
from collections import deque
from collections.abc import Iterable, Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from operator import attrgetter
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.redaction import redact_text
from mantle.core.tenancy import TenantContext
from mantle.substrate.research_findings_protocol import Baseline
from mantle.substrate.research_records_protocol import ExpRecordStore
from mantle.substrate.research_weekly_protocol import (
    InvalidWeekly,
    Issue,
    Value,
    WeeklyNotFound,
    WeeklyStore,
    WeekRun,
)

from .boards import Boards
from .exports import export_table
from .metric_names import value_of
from .records import grade

MAX_PICKS = 10
MAX_CLUES = 5
MAX_OTHERS = 80
LEADING = 5
"""How far down the project's ranking an experiment still counts as one of the best."""
WRITING = timedelta(hours=1)
"""After this long without an end, the bots are not writing any more."""
_TIER = {"main": 5, "target": 3, "locate": 1, "guard": 1}
_CRASHED = ("failed", "crashed")

STANDARD = """周报的标准（服务器会检查，不合格的退回）：
- 给忙人看的一页：能用图说清的不写字，一条一句话，不写套话，不复述指标。每个字段都有字数上限。
- 优先写候选里的实验；记录的结论写着不成立、和父实验持平的，不算进展，除非它指出了方向。role 三选一：lead 主指标稳定超过全部基线，比父实验有提升，在项目里排前五；edge 总分不突出，但有单项指标稳定是项目最好（SOTA）；clue 没有涨分，但带来了发现、现象、问题，或者指出了下一步，必须写 next。三样都不沾的不要写。
- 重点先行：experiments 3 到 5 个，最值得看的排最前，同一系列只留最有代表性的一个。
- why 写观察到什么、所以想解决什么；design 写具体改了哪一处、怎么改；result 写说明了什么、为什么会这样，不列一串数字。只有一个种子的，要说明还没重复过。
- 数字、对比图和 LaTeX 表由服务器从训练记录里取。正文里写到带小数的数，必须和记录或发现原文一致。
- 图用 figures 交结构，不交 SVG：3 到 12 个节点，从左到右是数据流，kind 取 input、module、new（这个实验新加或改动的）、loss、output。节点名用读者看得懂的词，不用变量名。先读代码或设计再画，不确定的不画。"""


class _Part(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True)


class Experiment(_Part):
    ref: str = Field(max_length=100)
    role: Literal["lead", "edge", "clue"]
    title: str = Field(min_length=2, max_length=28)
    why: str = Field(min_length=6, max_length=80)
    design: str = Field(min_length=6, max_length=100)
    result: str = Field(min_length=6, max_length=120)
    metrics: list[str] = Field(default_factory=list, max_length=6)
    next: str = Field(default="", max_length=80)


class Experiments(_Part):
    items: list[Experiment] = Field(min_length=1, max_length=5)


class Node(_Part):
    id: str = Field(pattern=r"^[a-z0-9_-]{1,16}$")
    label: str = Field(min_length=1, max_length=16)
    note: str = Field(default="", max_length=26)
    kind: Literal["input", "module", "new", "loss", "output"] = "module"


class Edge(_Part):
    source: str = Field(alias="from")
    target: str = Field(alias="to")
    label: str = Field(default="", max_length=12)


class Figure(_Part):
    ref: str = Field(max_length=100)
    caption: str = Field(min_length=4, max_length=60)
    nodes: list[Node] = Field(min_length=3, max_length=12)
    edges: list[Edge] = Field(min_length=2, max_length=20)


class Figures(_Part):
    items: list[Figure] = Field(min_length=1, max_length=3)


class Found(_Part):
    ref: str = Field(pattern=r"^F-[0-9]{2,6}$")
    say: str = Field(min_length=6, max_length=100)
    so: str = Field(default="", max_length=70)


class Findings(_Part):
    items: list[Found] = Field(min_length=1, max_length=6)


class Paper(_Part):
    doc: UUID | None = None
    say: str = Field(min_length=4, max_length=120)
    items: list[str] = Field(default_factory=list, max_length=4)
    gap: str = Field(default="", max_length=100)


class Point(_Part):
    text: str = Field(min_length=4, max_length=80)
    ref: str = Field(default="", max_length=100)


class Step(_Part):
    text: str = Field(min_length=4, max_length=60)
    why: str = Field(default="", max_length=80)


class Summary(_Part):
    headline: str = Field(min_length=6, max_length=60)
    points: list[Point] = Field(min_length=1, max_length=3)
    next: list[Step] = Field(min_length=1, max_length=4)


_MODELS: dict[str, type[_Part]] = {
    "experiments": Experiments,
    "figures": Figures,
    "findings": Findings,
    "paper": Paper,
    "summary": Summary,
}


def due(now: datetime, zone: str, day: int, minute: int) -> tuple[datetime, datetime, datetime]:
    """The last time a report was due, the time before it and the next one, in UTC."""
    where = ZoneInfo(zone)
    local = now.astimezone(where)
    at = time(minute // 60, minute % 60)
    last = local.date() - timedelta(days=(local.weekday() - day) % 7)

    def instant(weeks: int) -> datetime:
        return datetime.combine(last + timedelta(weeks=weeks), at, where).astimezone(UTC)

    shift = -1 if instant(0) > now else 0
    return instant(shift), instant(shift - 1), instant(shift + 1)


def short(key: str) -> str:
    """``val/mRecall_at_50_triplet`` as a table head: ``mR@50 triplet``."""
    text = re.sub(r"^(val|test|valid|eval)/", "", key)
    text = re.sub(r"_at_(\d+)", r"@\1", text)
    text = re.sub(r"(?<![a-z])mRecall|mean_recall", "mR", text, flags=re.I)
    text = re.sub(r"recall", "R", text, flags=re.I)
    return re.sub(r"[_/]+", " ", text).strip()[:28] or key[:28]


def _cut(text: str, limit: int) -> str:
    """The first sentence or two that fit, without marks that point elsewhere."""
    clean = " ".join(re.sub(r"\[\^[^\]]*\]|\[\[|\]\]", "", text).split())
    if len(clean) <= limit:
        return clean
    ends = [m.end() for m in re.finditer(r"[。；！？]", clean[:limit])]
    return clean[: ends[-1]] if ends and ends[-1] > limit // 3 else clean[: limit - 1] + "…"


_DECIMAL = re.compile(r"(?<![\w.])\d{1,6}\.\d{1,6}(?![\w]*\.\d)")


def strange_numbers(text: str, values: Iterable[float], sources: str) -> list[str]:
    """Numbers with a fraction that neither a measurement nor a source has."""
    known = [abs(v) for v in values]
    out = []
    for raw in _DECIMAL.findall(text):
        places = len(raw.split(".")[1])
        near = 0.500001 * 10**-places
        if raw not in sources and not any(abs(v - float(raw)) <= near for v in known):
            out.append(raw)
    return out


def _texts(value: object) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _texts(item)
    elif isinstance(value, list):
        for item in value:
            yield from _texts(item)


def _graph(figure: Figure) -> None:
    ids = [n.id for n in figure.nodes]
    if len(set(ids)) != len(ids):
        raise InvalidWeekly(f"{figure.ref} 的图有重复的节点 id")
    if all(n.kind != "new" for n in figure.nodes):
        raise InvalidWeekly(f"{figure.ref} 的图没有标出新加或改动的部分（kind 为 new）")
    into = dict.fromkeys(ids, 0)
    out: dict[str, list[str]] = {key: [] for key in ids}
    for edge in figure.edges:
        if edge.source not in into or edge.target not in into or edge.source == edge.target:
            raise InvalidWeekly(f"{figure.ref} 的连线 {edge.source}→{edge.target} 对不上节点")
        into[edge.target] += 1
        out[edge.source].append(edge.target)
    if any(not into[key] and not out[key] for key in ids):
        raise InvalidWeekly(f"{figure.ref} 的图里有没连上的节点")
    ready, seen = deque(k for k in ids if not into[k]), 0
    while ready:
        seen += 1
        for target in out[ready.popleft()]:
            into[target] -= 1
            if not into[target]:
                ready.append(target)
    if seen != len(ids):
        raise InvalidWeekly(f"{figure.ref} 的图有环；数据流从左到右画，不画回路")


@dataclass
class Weeklies:
    store: WeeklyStore
    records: ExpRecordStore
    boards: Boards
    clock: Clock
    ids: IdSource

    # ------------------------------------------------------------ picking
    async def compose(
        self, ctx: TenantContext, scope: str, start: datetime, end: datetime
    ) -> JsonObject:
        """What the week brought, in the order a reader should see it."""
        found = await self.store.material(ctx, scope, start, end)
        record = await self.records.get(ctx, scope, "project", None)
        spec: dict[str, Any] = dict(record.spec) if record else {}
        metrics = [m for m in spec.get("metrics", []) if isinstance(m, dict) and m.get("key")][:12]
        primary = str(spec.get("primary") or (metrics[0]["key"] if metrics else ""))
        goals = {str(m["key"]): str(m.get("goal", "max")) for m in metrics}
        lower = {key for key, goal in goals.items() if goal == "min"}
        measured = (
            await self.store.values(
                ctx, [r.run_id for r in found.runs], primary, list(goals), lower=primary in lower
            )
            if primary
            else {}
        )
        by_code = {b.code: b for b in await self.boards.findings.baselines(ctx, scope)}
        bases = [by_code[c] for c in spec.get("baselines", []) if c in by_code][:4]
        lead_by = -1.0 if primary in lower else 1.0

        def strength(b: Baseline) -> float:
            said = value_of(b.metrics, primary)
            return lead_by * float(said) if isinstance(said, int | float) else -math.inf

        # The strongest one comes first: that is what a gain is measured against.
        bases.sort(key=strength, reverse=True)
        base_values: list[dict[str, float]] = []
        for b in bases:
            row = {}
            for key in goals:
                said = value_of(b.metrics, key)
                if isinstance(said, int | float) and not isinstance(said, bool):
                    row[key] = float(said)
            base_values.append(row)

        this_week = [r for r in found.runs if r.ended_at and start <= r.ended_at < end]
        chosen: dict[UUID, WeekRun] = {}
        for run in sorted(this_week, key=lambda r: r.run_id not in measured):
            chosen.setdefault(run.variant_id, run)
        # What each variant reached so far: its newest run with numbers, this week's first.
        reached: dict[UUID, dict[str, Value]] = {}
        for run in [*chosen.values(), *found.runs]:
            if run.run_id in measured and run.ended_at:
                reached.setdefault(run.variant_id, {v.key: v for v in measured[run.run_id]})
        some = [r.run_id for r in chosen.values() if r.run_id in measured]
        usual = await self.boards.usual_steps(ctx, some, list(goals)) if some else {}

        def better(key: str, a: float, b: float) -> bool:
            return a < b if key in lower else a > b

        # Two readings: the checkpoint one would report, and the mean once the run has settled.
        # What is best only in the first is a lucky evaluation.
        peaks, means = (
            {
                key: [read(row[key]) for row in reached.values() if key in row]
                + [row[key] for row in base_values if key in row]
                for key in goals
            }
            for read in (attrgetter("value"), attrgetter("mean"))
        )

        def top(key: str, value: Value) -> bool:
            return len(peaks[key]) > 1 and not any(
                better(key, other, mine)
                for others, mine in ((peaks[key], value.value), (means[key], value.mean))
                for other in others
            )

        kept = {
            row.subject_id: dict(row.notes)
            for row in await self.records.many(ctx, scope, [r.variant_id for r in chosen.values()])
        }
        order = {f.code: n for n, f in enumerate(found.findings)}
        codes: dict[UUID, list[str]] = {}
        for f in found.findings:
            for variant_id in f.variants:
                codes.setdefault(variant_id, []).append(f.code)

        by_ref = {r.ref: r.variant_id for r in found.runs}

        def named(run: WeekRun) -> UUID | None:
            """The experiment a change says it starts from, when no parent is on record: it may
            be one of another idea."""
            refs = re.findall(r"[a-z0-9][a-z0-9-]*/[a-z0-9][a-z0-9.-]*[a-z0-9]", run.change)
            return next((by_ref[r] for r in refs if r in by_ref and r != run.ref), None)

        ranked: list[tuple[tuple[int, float, str], WeekRun, dict[str, Any]]] = []
        for run in chosen.values():
            cells = reached.get(run.variant_id, {}) if run.run_id in measured else {}
            main = cells.get(primary)
            decision = kept.get(run.variant_id, {}).get("decision")
            dropped = isinstance(decision, dict) and decision.get("do") == "drop"
            tops = [] if dropped else [k for k in goals if k in cells and top(k, cells[k])]
            against = [row[primary] for row in base_values if primary in row]
            ahead = (
                main is not None
                and bool(against)
                and all(better(primary, main.mean, a) for a in against)
            )
            # A change that leaves its parent where it was is no progress, however high both are.
            parent_id = run.parent_id or named(run)
            parent = reached.get(parent_id, {}).get(primary) if parent_id else None
            gained = parent is None or (
                main is not None
                and lead_by * (main.mean - parent.mean) > usual.get(primary, 0.0) / 2
            )
            place = 1 + sum(better(primary, v, main.mean) for v in means[primary]) if main else None
            linked = codes.get(run.variant_id, [])
            leads = ahead and gained and not dropped and place is not None and place <= LEADING
            hint = "lead" if leads else "edge" if tops else "clue" if linked else ""
            weight = sum(_TIER.get(str(m.get("tier")), 1) for m in metrics if m["key"] in tops)
            rank = (
                (0, float((place or 0) - weight), run.ref)
                if hint == "lead"
                else (1, float(-weight), run.ref)
                if hint == "edge"
                # Of those without a gain, the ones behind the latest findings.
                else (2, float(min(order[c] for c in linked)), run.ref)
                if linked
                else (3, 0.0, run.ref)
            )
            about: dict[str, Any] = {
                "values": cells, "tops": tops, "ahead": ahead, "place": place, "role": hint,
                "findings": linked,
            }  # fmt: skip
            ranked.append((rank, run, about))
        ranked.sort(key=lambda r: r[0])
        clues = [row for row in ranked if row[2]["role"] == "clue"]
        first = [r for r in ranked if r[2]["role"] in ("lead", "edge")][: MAX_PICKS - 3]
        first += clues[: min(MAX_CLUES, MAX_PICKS - len(first))]
        listed = {row[1].ref for row in first}
        ranked = first + [row for row in ranked if row[1].ref not in listed]

        picks: list[dict[str, Any]] = []
        for _, run, about in ranked:
            cells_out = {}
            for key, reading in about["values"].items():
                value = reading.value
                cell: dict[str, Any] = {"value": round(value, 4), "top": key in about["tops"]}
                if base_values and key in base_values[0]:
                    base = base_values[0][key]
                    good = base - value if key in lower else value - base
                    cell["delta"] = round(value - base, 4)
                    cell["level"] = grade(good, base, {}, usual.get(key))["level"]
                cells_out[key] = cell
            step = next((v.step for v in about["values"].values()), None)
            picks.append(
                {
                    "ref": run.ref,
                    "variant_id": str(run.variant_id),
                    "run_id": str(run.run_id),
                    "title": redact_text(run.title),
                    "idea": redact_text(run.idea),
                    "change": redact_text(run.change)[:600],
                    "result": redact_text(run.result)[:600],
                    "ended": run.end_reason or run.status,
                    "crashed": (run.end_reason or run.status) in _CRASHED,
                    "step": step,
                    "place": about["place"],
                    "role": about["role"],
                    "findings": about["findings"],
                    "values": cells_out,
                }
            )
        data: dict[str, Any] = {
            "metrics": [
                {
                    "key": m["key"],
                    "label": str(m.get("label") or short(m["key"])),
                    "goal": goals[m["key"]],
                    "tier": str(m.get("tier") or ""),
                }
                for m in metrics
            ],
            "primary": primary,
            "baselines": [
                {"code": b.code, "name": redact_text(b.method).split(" · ")[0], "values": row}
                for b, row in zip(bases, base_values, strict=True)
            ],
            "picks": picks[: len(listed)],
            "others": picks[len(listed) :][:MAX_OTHERS],
            "findings": [
                {
                    "code": f.code,
                    "id": str(f.id),
                    "kind": f.kind,
                    "title": redact_text(f.title),
                    "status": f.status,
                    "new": f.new,
                }
                for f in found.findings
            ],
            "documents": [
                {
                    "id": str(d.id),
                    "name": redact_text(d.name),
                    "updated_at": d.updated_at.isoformat(),
                }
                for d in found.documents
            ],
            "stats": {
                "runs": len(this_week),
                "experiments": len(chosen),
                "left": len(chosen) - len(listed),
                "findings": sum(f.new for f in found.findings),
                "running": found.running,
                "queued": found.queued,
            },
        }
        return data

    async def draft(self, ctx: TenantContext, scope: str, start: datetime, end: datetime) -> Issue:
        """The issue of this week with what the server knows now. Texts already written stay."""
        now = self.clock.now()
        data = await self.compose(ctx, scope, start, min(end, now + timedelta(seconds=1)))
        return await self.store.save(ctx, Issue(self.ids(), scope, start, end, data), now)

    # ------------------------------------------------------------ writing
    async def current(self, ctx: TenantContext, scope: str) -> Issue:
        rows = await self.store.issues(ctx, scope)
        if not rows:
            raise WeeklyNotFound
        return max(rows, key=lambda r: (r.started_at or r.period_start, r.period_end))

    async def write(
        self, ctx: TenantContext, scope: str, part: str, content: JsonObject, bot: UUID
    ) -> Issue:
        issue = await self.current(ctx, scope)
        checked = await self.check(ctx, issue, part, content)
        kept = {**checked, "by": str(bot), "at": self.clock.now().isoformat()}
        return await self.store.write(ctx, issue.id, part, kept, self.clock.now())

    async def check(
        self, ctx: TenantContext, issue: Issue, part: str, content: JsonObject
    ) -> JsonObject:
        model = _MODELS.get(part)
        if model is None:
            raise InvalidWeekly("part 只能是 " + "、".join(_MODELS))
        try:
            said = model.model_validate(content)
        except ValidationError as error:
            raise InvalidWeekly(
                "；".join(
                    f"{'.'.join(map(str, e['loc'])) or part}：{e['msg']}"
                    for e in error.errors(include_input=False, include_url=False)[:6]
                )
            ) from None
        data: dict[str, Any] = dict(issue.data)
        picks = {p["ref"]: p for p in (*data["picks"], *data["others"])}
        if isinstance(said, Experiments | Figures):
            refs = [item.ref for item in said.items]
            for ref in refs:
                if ref not in picks:
                    raise InvalidWeekly(f"{ref} 不是这周跑完的实验")
            if len(set(refs)) != len(refs):
                raise InvalidWeekly("同一个实验只写一次")
        if isinstance(said, Experiments):
            for item in said.items:
                self._role(item, picks[item.ref], [m["key"] for m in data["metrics"]])
        elif isinstance(said, Figures):
            for figure in said.items:
                _graph(figure)
        elif isinstance(said, Findings):
            codes = {f["code"] for f in data["findings"]}
            if odd := [i.ref for i in said.items if i.ref not in codes]:
                raise InvalidWeekly(f"{'、'.join(odd)} 不是这周新增或更新的发现")
        elif isinstance(said, Paper):
            if said.doc and str(said.doc) not in {d["id"] for d in data["documents"]}:
                raise InvalidWeekly("doc 不是这周改过的文档")
        elif isinstance(said, Summary):
            if missing := [p for p in ("experiments", "findings") if not self._has(issue, p)]:
                raise InvalidWeekly(f"先写好 {'、'.join(missing)}，再写 summary")
        plain = said.model_dump(mode="json", by_alias=True)
        await self._numbers(ctx, issue, plain, picks)
        return plain

    @staticmethod
    def _has(issue: Issue, part: str) -> bool:
        data: dict[str, Any] = dict(issue.data)
        # A week without anything to say about it needs no such part.
        return part in issue.parts or not data["picks" if part == "experiments" else part]

    @staticmethod
    def _role(item: Experiment, pick: dict[str, Any], keys: Sequence[str]) -> None:
        values = pick["values"]
        if item.role == "lead" and pick["role"] != "lead":
            raise InvalidWeekly(
                f"{item.ref} 不能写成 lead：要稳定超过全部基线、比父实验有提升，并在项目前 {LEADING}"
            )
        if item.role == "edge" and not any(c["top"] for c in values.values()):
            raise InvalidWeekly(f"{item.ref} 没有哪一项是项目最好，不能写成 edge")
        if item.role == "clue" and not item.next:
            raise InvalidWeekly(
                f"{item.ref} 没有涨分，要在 next 写清它指出的下一步，否则不要写进周报"
            )
        if odd := [k for k in item.metrics if k not in values]:
            raise InvalidWeekly(
                f"{item.ref} 没有指标 {'、'.join(odd)}，可以用：{'、'.join(k for k in keys if k in values)}"
            )
        if values and not item.metrics:
            raise InvalidWeekly(f"{item.ref} 要在 metrics 里挑 1 到 6 个最说明问题的指标来画图")

    async def _numbers(
        self,
        ctx: TenantContext,
        issue: Issue,
        plain: JsonObject,
        picks: dict[str, dict[str, Any]],
    ) -> None:
        data: dict[str, Any] = dict(issue.data)
        values = [row for b in data["baselines"] for row in b["values"].values()]
        for pick in picks.values():
            for cell in pick["values"].values():
                values += [cell["value"], cell.get("delta", cell["value"])]
        text = "\n".join(t for key in plain if key != "doc" for t in _texts(plain[key]))
        if not strange_numbers(text, values, ""):
            return
        sources = [p[k] for p in picks.values() for k in ("change", "result", "title")]
        sources += [
            t for f in await self.boards.findings.findings(ctx, issue.scope_id)
            for t in (f.title, f.body)
        ]  # fmt: skip
        known = [UUID(p["variant_id"]) for p in picks.values()]
        for record in await self.records.many(ctx, issue.scope_id, known):
            sources.append(str(record.notes.get("analysis", "")))
        if odd := strange_numbers(text, values, "\n".join(sources)):
            raise InvalidWeekly(
                f"{'、'.join(odd[:6])} 在训练记录、实验记录和发现里都没有。改成有出处的数，或者去掉"
            )

    # ------------------------------------------------------------ reading
    def state(self, issue: Issue) -> str:
        if issue.done_at is not None:
            return "done"
        if issue.started_at is None:
            return "draft"
        return "writing" if self.clock.now() - issue.started_at < WRITING else "stalled"

    def view(self, issue: Issue) -> dict[str, Any]:
        """The issue as it is read: what no bot has written yet is filled from the records."""
        data: dict[str, Any] = dict(issue.data)
        parts: dict[str, Any] = deepcopy(dict(issue.parts))
        picks = {p["ref"]: p for p in (*data["picks"], *data["others"])}
        if "experiments" not in parts:
            parts["experiments"] = {
                "auto": True,
                "items": [_auto(p, data) for p in data["picks"][:4]],
            }
        # The list may have changed since the bots wrote; what left it has no numbers any more.
        for part in ("experiments", "figures"):
            if part in parts:
                parts[part]["items"] = [i for i in parts[part]["items"] if i["ref"] in picks]
        shown = {
            i["ref"] for p in ("experiments", "figures") if p in parts for i in parts[p]["items"]
        }
        known = {f["code"]: f for f in data["findings"]}
        if "findings" not in parts:
            new = [f for f in data["findings"] if f["new"]]
            parts["findings"] = {
                "auto": True,
                "items": [
                    {"ref": f["code"], "say": _cut(f["title"], 100), "so": ""} for f in new[:5]
                ],
            }
        for item in parts["findings"]["items"]:
            about = known.get(item["ref"], {})
            item["kind"], item["id"] = about.get("kind", ""), about.get("id", "")
        return {
            "id": str(issue.id),
            "scope_id": issue.scope_id,
            "period_start": issue.period_start,
            "period_end": issue.period_end,
            "state": self.state(issue),
            "task_id": str(issue.task_id) if issue.task_id else None,
            "updated_at": issue.updated_at,
            "stats": data["stats"],
            "metrics": data["metrics"],
            "baselines": data["baselines"],
            "picks": {
                ref: {k: p[k] for k in ("variant_id", "run_id", "title", "step", "place", "values")}
                for ref, p in picks.items()
                if ref in shown
            },
            "left": sorted(ref for ref in picks if ref not in shown),
            "documents": data["documents"],
            "parts": parts,
            "table": _table(data, [i["ref"] for i in parts["experiments"]["items"]]),
        }

    def brief(self, issue: Issue) -> str:
        """For the bots: what there is to write about, the rules, and what is written already."""
        data: dict[str, Any] = dict(issue.data)
        names = {m["key"]: m["label"] for m in data["metrics"]}
        stats = data["stats"]
        lines = [
            f"周报 {issue.period_start:%Y-%m-%d} 至 {issue.period_end:%Y-%m-%d}",
            f"跑完 {stats['runs']} 次、{stats['experiments']} 个实验；最值得看的 {len(data['picks'])} 个排在前面。",
            "",
            STANDARD,
            "",
            "候选实验，按值得看的程度排：",
        ]
        for p in data["picks"]:
            cells = "，".join(
                f"{key} {c['value']:g}"
                + (
                    f"（对 {data['baselines'][0]['code']} {c['delta']:+.4g}）"
                    if "delta" in c
                    else ""
                )
                + ("【项目最好】" if c["top"] else "")
                for key, c in p["values"].items()
            )
            lines += [
                f"- {p['ref']}（建议 {p['role']}）{p['title']}",
                f"  想法：{p['idea']}。改动：{_cut(p['change'], 260)}",
                *([f"  记录的结论：{_cut(p['result'], 260)}"] if p["result"] else []),
                f"  指标（第 {p['step']} 步）：{cells}"
                if cells
                else "  没有项目指标，多半是离线小检验",
                *([f"  相关发现：{'、'.join(p['findings'])}"] if p["findings"] else []),
            ]
        if data["others"]:
            lines += [
                "",
                "其余实验没有涨分，也没有关联的发现。有哪个确实指出了方向，可以按 clue 补进来，不能凑数：",
            ]
            for p in data["others"]:
                said = f"：{_cut(p['result'], 70)}" if p["result"] else ""
                lines.append(f"- {p['ref']} {_cut(p['title'], 40)}{said}")
        lines += ["", "这周新增或更新的发现："]
        lines += [
            f"- {f['code']}（{f['kind']}{'' if f['new'] else '，旧的，这周更新'}）{f['title']}"
            for f in data["findings"]
        ] or ["- 没有"]
        lines += ["", "这周改过的文档（论文草稿在这里，把 id 填进 doc 可以读正文）："]
        lines += [f"- {d['name']}：{d['id']}" for d in data["documents"]] or ["- 没有"]
        lines += ["", "指标名：" + "，".join(f"{k} = {v}" for k, v in names.items())]
        done = [p for p in _MODELS if p in issue.parts]
        lines += ["", "已写好的部分：" + ("、".join(done) or "还没有")]
        for part in done:
            lines.append(f"[{part}] " + " / ".join(_texts(_plain(issue.parts[part])))[:1500])
        return "\n".join(lines)

    def markdown(self, issue: Issue) -> str:
        """The same report as plain Markdown, to paste somewhere else."""
        v = self.view(issue)
        names = {m["key"]: m["label"] for m in v["metrics"]}
        parts = v["parts"]
        out = [f"# 周报 {issue.period_start:%m-%d} 至 {issue.period_end:%m-%d}", ""]
        if top := parts.get("summary"):
            out += [f"**{top['headline']}**", "", *(f"- {p['text']}" for p in top["points"]), ""]
        if parts["experiments"]["items"]:
            out += ["## 重点实验", ""]
        for item in parts["experiments"]["items"]:
            cells = v["picks"][item["ref"]]["values"]
            said = "，".join(
                f"{names[k]} {cells[k]['value']:.2f}"
                + (f"（{cells[k]['delta']:+.2f}）" if "delta" in cells[k] else "")
                for k in item["metrics"]
                if k in cells
            )
            rows = (("为什么", item["why"]), ("怎么做", item["design"]), ("说明什么", item["result"]),
                    ("数字", said), ("下一步", item["next"]))  # fmt: skip
            out += [f"### {item['title']}（{item['ref']}）", ""]
            out += [*(f"- {name}：{text}" for name, text in rows if text), ""]
        if v["table"]:
            out += ["## 指标", "", v["table"]["markdown"], ""]
        if parts["findings"]["items"]:
            out += ["## 发现、现象和问题", ""]
            out += [
                f"- {i['ref']} {i['say']}" + (f" → {i['so']}" if i["so"] else "")
                for i in parts["findings"]["items"]
            ]
            out.append("")
        if paper := parts.get("paper"):
            out += ["## 论文草稿", "", paper["say"], *(f"- {i}" for i in paper["items"])]
            out += [f"- 还缺：{paper['gap']}"] if paper["gap"] else []
            out.append("")
        if top:
            out += ["## 下周", ""]
            out += [
                f"{n}. {s['text']}" + (f"：{s['why']}" if s["why"] else "")
                for n, s in enumerate(top["next"], 1)
            ]
        return "\n".join(out).strip() + "\n"


def _plain(part: object) -> JsonObject:
    return (
        {k: v for k, v in part.items() if k not in ("by", "at")} if isinstance(part, dict) else {}
    )


def _auto(pick: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    """An entry made of what the record says, until a bot has written a better one."""
    order = [m["key"] for m in data["metrics"] if m["key"] in pick["values"]]
    order.sort(key=lambda k: (not pick["values"][k]["top"], k != data["primary"]))
    return {
        "ref": pick["ref"],
        "role": pick["role"],
        "title": _cut(pick["title"] or pick["ref"], 28),
        "why": _cut(pick["idea"], 80),
        "design": _cut(pick["change"], 100),
        "result": _cut(pick["result"], 120),
        "metrics": order[:5],
        "next": "",
    }


def _table(data: dict[str, Any], refs: list[str]) -> dict[str, Any] | None:
    """The baselines and the experiments of the report, as the LaTeX a paper wants."""
    picks = {p["ref"]: p for p in (*data["picks"], *data["others"])}
    rows: list[tuple[dict[str, str], dict[str, float], str | None]] = [
        ({"kind": "baseline", "label": b["name"]}, b["values"], None)
        for b in data["baselines"]
        if b["values"]
    ]
    rows += [
        (
            {"kind": "variant", "label": ref},
            {k: c["value"] for k, c in picks[ref]["values"].items()},
            ref,
        )
        for ref in refs
        if picks[ref]["values"]
    ]
    metrics = [m for m in data["metrics"] if any(m["key"] in values for _, values, _ in rows)]
    if not metrics or not any(ref for *_, ref in rows):
        return None
    spec: dict[str, Any] = {
        "rows": [row for row, *_ in rows],
        "metrics": [{"key": m["key"], "label": m["label"], "goal": m["goal"]} for m in metrics],
    }
    cells: tuple[JsonObject, ...] = tuple(
        {
            "row": i,
            "col": j,
            "metric": m["key"],
            "value": values.get(m["key"]),
            "citation": None,
            "unfinished": False,
        }
        for i, (_, values, _) in enumerate(rows)
        for j, m in enumerate(metrics)
    )
    lines: list[dict[str, Any]] = []
    for row, values, ref in rows:
        found = [values.get(m["key"]) for m in metrics]
        lines.append({"label": row["label"], "ref": ref, "values": found})
    ranks = []
    for j, m in enumerate(metrics):
        there = {v for line in lines if (v := line["values"][j]) is not None and math.isfinite(v)}
        ranks.append(sorted(there, reverse=m["goal"] != "min")[:2])
    return {
        "metrics": [m["key"] for m in metrics],
        "rows": lines,
        "best": ranks,
        "latex": export_table(spec, cells, "latex", {"sources": False}),
        "markdown": export_table(spec, cells, "markdown", {"sources": False}),
    }
