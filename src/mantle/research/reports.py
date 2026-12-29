"""Weekly template v2 and deterministic manuscript checks (m32 §4.13)."""

import html
import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import JsonValue

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.research_boards_protocol import Board, InvalidBoard, Snapshot
from mantle.substrate.research_findings_protocol import Baseline, TestEval
from mantle.substrate.research_reports_protocol import (
    DraftRef,
    InvalidReport,
    Report,
    ReportMaterial,
    ReportNotFound,
    ReportStore,
    report_scope,
)

from .boards import Boards, warnings

TEMPLATE_VERSION = 2
# Keep each section readable and bound the saved UTF-8 report.
_SECTION_LIMIT = 100
_LABELS = {
    "finished": "已完成",
    "failed": "失败",
    "crashed": "崩溃",
    "stopped_by_user": "手动停止",
    "stopped_by_rule": "规则停止",
    "stopped_by_bot": "Bot 停止",
    "problem": "问题",
    "result": "结果",
    "phenomenon": "现象",
    "conclusion": "结论",
    "open": "待解决",
    "verified": "已验证",
    "resolved": "已解决",
    "rejected": "已否决",
    "unverified": "未核验",
    "consistent": "一致",
    "inconsistent": "不一致",
    "partial": "部分一致",
    "reported": "论文报告",
    "reproduced": "已复现",
    "val": "验证集",
    "test": "测试集",
}


def week_bounds(now: datetime, period: str, timezone: str) -> tuple[datetime, datetime]:
    """Return a half-open local calendar week as UTC instants, including DST changes."""
    try:
        zone = ZoneInfo(timezone)
    except (ValueError, ZoneInfoNotFoundError):
        raise InvalidReport("timezone") from None
    if period not in ("this", "last"):
        raise InvalidReport("period")
    today = now.astimezone(zone).date()
    monday = today - timedelta(days=today.weekday(), weeks=int(period == "last"))
    start = datetime.combine(monday, time.min, zone)
    return start.astimezone(UTC), (start + timedelta(days=7)).astimezone(UTC)


def _text(raw: object) -> str:
    """Never let untrusted titles, labels or statements become active Markdown."""
    text = " ".join(str(raw or "").split())
    text = text[:159] + "…" if len(text) > 160 else text
    return re.sub(r"([\\|*_\x60\[\]~{}])", r"\\\1", html.escape(text, quote=False))


def _label(raw: object) -> str:
    return _LABELS.get(str(raw), "未记录")


def _run(row: JsonObject) -> str:
    label = f"{_text(row.get('variant'))} {UUID(str(row['id']))}"
    step = row.get("step")
    if type(step) is int:
        label += f" · 第 {step} 步"
    return label


def _ended(row: JsonObject) -> str:
    text = _run(row) + " · " + _label(row.get("end_reason") or row.get("status"))
    codes = row.get("findings")
    if isinstance(codes, list):
        refs = sorted(
            {c for c in codes if isinstance(c, str) and re.fullmatch(r"F-[0-9]{1,10}", c)}
        )
        if refs:
            text += "（" + "、".join(refs[:10]) + "）"
    return text


@dataclass(frozen=True, slots=True)
class Comparison:
    board_id: UUID
    baseline_id: UUID
    metric: str
    value: float
    baseline_code: str
    delta: float
    same_step: bool


def _active(row: JsonObject, stat: Comparison | None) -> str:
    if stat is None:
        return _run(row)
    detail = f" · {_text(stat.metric)} {stat.value:.6g}（基线 {_text(stat.baseline_code)} {stat.delta:+.6g}"
    return _run(row) + detail + ("）" if stat.same_step else "，非同轮对比）")


def render_weekly(
    scope: str,
    start: datetime,
    timezone: str,
    material: ReportMaterial,
    comparisons: dict[UUID, Comparison],
) -> tuple[str, tuple[UUID, ...]]:
    """Only render allowlisted structured fields. Events contribute counts, never payloads."""
    first = start.astimezone(ZoneInfo(timezone)).date()
    project = _text(scope.rsplit("/project:", 1)[-1])
    lines = [f"# {project} 周报 · {first} – {first + timedelta(days=6)}", ""]
    sources: set[UUID] = set()
    events = material.events
    errors = sum(
        e.get("kind") in ("exp.run.error", "exp.run.nonfinite", "exp.run.stalled") for e in events
    )
    prefix = "最近 " if len(events) >= 1000 else ""
    lines.append(f"{prefix}实验事件 {len(events)} 条，异常 {errors} 条。")
    sources.update(UUID(str(e["id"])) for e in events)

    def section(
        name: str, items: tuple[JsonObject, ...], values: list[str], *, ordered: bool = False
    ) -> None:
        lines.extend(["", "## " + name])
        if not items:
            lines.append("- 暂无")
        for i, (row, value) in enumerate(zip(items[:_SECTION_LIMIT], values, strict=True), 1):
            sources.add(UUID(str(row["id"])))
            lines.append((f"{i}. " if ordered else "- ") + value)
        if len(items) > _SECTION_LIMIT:
            lines.append(f"- 仅列出前 {_SECTION_LIMIT} 项。")

    section("本周结束的运行", material.ended, [_ended(r) for r in material.ended[:_SECTION_LIMIT]])
    running = []
    for row in material.running[:_SECTION_LIMIT]:
        stat = comparisons.get(UUID(str(row["id"])))
        if stat:
            sources.update((stat.board_id, stat.baseline_id))
        running.append(_active(row, stat))
    section("正在运行", material.running, running)
    section(
        "新发现",
        material.findings,
        [
            f"{_text(r['code'])} {_text(r['title'])}（{_label(r['kind'])} · {_label(r['status'])}）"
            for r in material.findings[:_SECTION_LIMIT]
        ],
    )
    section(
        "待解决问题",
        material.open_findings,
        [
            f"{_text(r['code'])} {_text(r['title'])}"
            for r in material.open_findings[:_SECTION_LIMIT]
        ],
    )
    section(
        "论文结论核验变化",
        material.claims,
        [
            f"{_text(r['code'])} {_text(r['statement'])}（{_label(r['status'])}）"
            for r in material.claims[:_SECTION_LIMIT]
        ],
    )
    section(
        "基线变化",
        material.baselines,
        [
            f"{_text(r['code'])} {_text(r['method'])}（{_label(r['source'])} · {_label(r['eval_set'])}）"
            for r in material.baselines[:_SECTION_LIMIT]
        ],
    )
    queue = tuple(sorted(material.queued, key=lambda r: (int(str(r["rank"])), str(r["id"]))))
    section(
        "下周计划（队列顺序）",
        queue,
        [_text(r["variant"]) for r in queue[:_SECTION_LIMIT]],
        ordered=True,
    )
    return "\n".join(lines) + "\n", tuple(sorted(sources))


def _metric(board: Board, run: JsonObject, base: Baseline) -> str | None:
    """Use only board metrics that explicitly refer to this run or its variant."""
    widgets = board.definition.get("widgets")
    if not isinstance(widgets, list):
        return None
    for w in widgets:
        if not isinstance(w, dict):
            continue
        refs = w.get("runs", w.get("rows", [w.get("run")]))
        keys = w.get("metrics", [w.get("metric")])
        if not isinstance(refs, list) or not isinstance(keys, list):
            continue
        if not any(
            isinstance(ref, dict)
            and (
                ref.get("run") == run["id"]
                or (ref.get("variant") and ref["variant"] == run.get("variant"))
            )
            for ref in refs
        ):
            continue
        for key in keys:
            if (
                isinstance(key, str)
                and not key.startswith("test/")
                and type(base.metrics.get(key)) in (int, float)
            ):
                return key
    return None


_EMBED = re.compile(
    r"\{\{(?:(table):(T-[0-9]{1,10})|(figure):(G-[0-9]{1,10})|"
    r"(finding):(F-[0-9]{1,10})|(claim):(C-[0-9]{1,10})|"
    r"(variant):([a-z0-9][a-z0-9-]{0,47}/[a-z0-9][a-z0-9.-]{0,47}))\}\}"
)
_NUMBER = re.compile(r"(?<![a-zA-Z0-9_])(?:[0-9]{1,18}\.[0-9]{1,18}|[0-9]{1,18}[%％])")
_TEST_NUMBER = re.compile(r"(?:测试集|\btest\b)[^\n。；;]{0,48}[0-9]+", re.I)


# The number of a section and the number of a preprint are names, not results.
_NAMED_NUMBER = re.compile(
    r"^\s*#{1,6}\s+[0-9]+(?:\.[0-9]+)*|\barXiv[:\s]\s*[0-9]{4}\.[0-9]{4,5}", re.I
)


def _sourced(lines: list[str]) -> tuple[set[int], dict[int, int]]:
    """Lines whose numbers name a source, and the first row of the table each table row is in.

    A source is an embed on the same line. One embed in a table, or on the line of text right
    above or below it, holds for the whole table."""
    named = {n for n, line in enumerate(lines) if _EMBED.search(line)}
    tables: dict[int, int] = {}
    n = 0
    while n < len(lines):
        start = n
        while n < len(lines) and lines[n].lstrip().startswith("|"):
            tables[n] = start
            n += 1
        if n == start:
            n += 1
            continue
        near = set(range(start, n))
        # At most one blank line may stand between a table and its caption.
        for at in ((start - 1, start - 2), (n, n + 1)):
            text = [k for k in at if 0 <= k < len(lines)]
            if text and not lines[text[0]].strip():
                text = text[1:]
            near.update(text[:1])
        if near & named:
            named.update(range(start, n))
    return named, tables


def draft_references(text: str) -> tuple[list[tuple[str, str]], list[JsonValue]]:
    """Return unique embeds and line-only diagnostics, never an excerpt of the draft."""
    if len(text) > 262144:
        raise InvalidReport("draft")
    refs: dict[tuple[str, str], None] = {}
    issues: list[JsonValue] = []
    lines = text.splitlines()
    sourced, tables = _sourced(lines)
    told: set[int] = set()
    for line_no, line in enumerate(lines, 1):
        for match in _EMBED.finditer(line):
            kind, code = (x for x in match.groups() if x is not None)
            refs[kind, code] = None
            if len(refs) > 64:
                raise InvalidReport("references")
        rest = _EMBED.sub(" ", line)
        reason = None
        if "{{" in rest:
            reason = "invalid_reference"
        elif _TEST_NUMBER.search(rest):
            reason = "unverified_test_metric"
        elif _NUMBER.search(_NAMED_NUMBER.sub(" ", rest)) and line_no - 1 not in sourced:
            # A table without a source is one thing to fix, not one per row.
            table = tables.get(line_no - 1)
            if table is None or table not in told:
                reason = "unsourced_number"
            if table is not None:
                told.add(table)
        if reason and len(issues) < 100:
            issues.append({"kind": "text", "code": str(line_no), "reason": reason})
    return list(refs), issues


@dataclass
class Reports:
    store: ReportStore
    boards: Boards
    clock: Clock
    ids: IdSource

    async def reports(
        self, ctx: TenantContext, scope: str, period: str | None = None, timezone: str | None = None
    ) -> list[Report]:
        report_scope(ctx, scope)
        start = None
        if period is not None:
            start = week_bounds(
                self.clock.now(), period, timezone or await self.store.timezone(ctx)
            )[0]
        return await self.store.reports(ctx, scope, start)

    async def _comparisons(
        self, ctx: TenantContext, scope: str, material: ReportMaterial
    ) -> dict[UUID, Comparison]:
        results: dict[UUID, Comparison] = {}
        if not material.running:
            return results
        bases = {
            b.id: b
            for b in await self.boards.findings.baselines(ctx, scope)
            if b.scope_id == scope and b.eval_set == "val"
        }
        if not bases:
            return results
        for board in await self.boards.store.boards(ctx, scope):
            if board.scope_id != scope or board.baseline_id not in bases:
                continue
            base = bases[board.baseline_id]
            for row in material.running[:_SECTION_LIMIT]:
                run_id = UUID(str(row["id"]))
                if run_id in results or not (key := _metric(board, row, base)):
                    continue
                step = row.get("step")
                if type(step) is not int:
                    continue
                try:
                    values = await self.boards.store.metric_values(ctx, scope, run_id, [key], step)
                except (InvalidBoard, LookupError):
                    continue
                if key not in values:
                    continue
                step, value = values[key]
                delta = value - float(str(base.metrics[key]))
                if math.isfinite(delta):
                    results[run_id] = Comparison(
                        board.id, base.id, key, value, base.code, delta, step == base.step
                    )
        return results

    async def generate(
        self,
        ctx: TenantContext,
        scope: str,
        period: str = "last",
        timezone: str | None = None,
        *,
        automatic: bool = False,
    ) -> Report:
        report_scope(ctx, scope)
        now = self.clock.now()
        zone = timezone or await self.store.timezone(ctx)
        start, end = week_bounds(now, period, zone)
        if automatic:
            for previous in await self.store.reports(ctx, scope, start):
                if previous.template_version == TEMPLATE_VERSION:
                    return previous
        material = await self.store.material(ctx, scope, start, end)
        body, sources = render_weekly(
            scope, start, zone, material, await self._comparisons(ctx, scope, material)
        )
        report = Report(self.ids(), scope, start, end, TEMPLATE_VERSION, body, sources, now)
        return await self.store.save_report(ctx, report, replace_existing=not automatic)

    async def _test_sources(self, ctx: TenantContext, snap: Snapshot) -> bool:
        # A reproduced baseline links to the locked test result through its baseline record.
        done: dict[UUID, TestEval] = {}
        linked: dict[UUID, UUID] = {}
        for cell in snap.cells:
            key = cell.get("metric")
            if cell.get("value") is None or not isinstance(key, str):
                continue
            if cell.get("eval_set") != "test" and not key.startswith("test/"):
                continue
            src = cell.get("source")
            if not isinstance(src, dict) or src.get("kind") not in ("test_eval", "baseline"):
                return False
            try:
                target = UUID(str(src["id"]))
                if src["kind"] == "baseline":
                    if target not in linked:
                        b = await self.boards.findings.get_baseline(ctx, target)
                        if (
                            b.scope_id != snap.scope_id
                            or b.source != "reproduced"
                            or b.test_eval_id is None
                        ):
                            return False
                        linked[target] = b.test_eval_id
                    target = linked[target]
                if target not in done:
                    ev = await self.boards.findings.get_test_eval(ctx, target)
                    if ev.state != "done" or ev.superseded_by is not None:
                        return False
                    done[target] = ev
                result = done[target]
                if (
                    str(result.run_id) != cell.get("run_id")
                    or result.metrics.get(key) != cell["value"]
                ):
                    return False
            except (LookupError, ValueError):
                return False
        return True

    async def _inspect(
        self, ctx: TenantContext, scope: str, ref: DraftRef
    ) -> tuple[str, list[str]]:
        if ref.kind == "finding":
            finding = await self.boards.findings.get_finding(ctx, ref.id)
            if finding.scope_id != scope:
                raise ReportNotFound
            return finding.status, ["open_finding"] if finding.status == "open" else []
        if ref.kind == "claim":
            claim = await self.boards.findings.get_claim(ctx, ref.id)
            if claim.scope_id != scope:
                raise ReportNotFound
            return claim.status, [claim.status + "_claim"] if claim.status in (
                "unverified",
                "inconsistent",
            ) else []
        if ref.kind == "variant":
            return "available", []
        snap = await self.boards.store.get_snapshot(ctx, ref.id)
        if snap.scope_id != scope:
            raise ReportNotFound
        try:
            stale = bool((await self.boards.status(ctx, snap))["stale"])
        except (LookupError, ValueError):
            stale = True
        flags = warnings(snap.cells)
        reasons = ["stale_snapshot"] if stale else []
        if not await self._test_sources(ctx, snap):
            reasons.append("unverified_test_metric")
        if any(
            isinstance(src := c.get("source"), dict) and src.get("kind") == "baseline"
            for c in snap.cells
        ) and set(flags) & {"mixed_eval_sets", "different_steps", "different_checkpoint_rules"}:
            reasons.append("inconsistent_baseline")
        if "missing_value" in flags:
            reasons.append("missing_value")
        return "stale" if stale else "current", reasons

    async def check(
        self, ctx: TenantContext, scope: str, text: str, doc_id: UUID | None = None
    ) -> JsonObject:
        report_scope(ctx, scope)
        targets, issues = draft_references(text)
        materials: list[JsonValue] = []
        refs: list[DraftRef] = []
        for kind, code in targets:
            ref = await self.store.resolve_ref(ctx, scope, kind, code)
            if ref is None:
                status, reasons = "missing", ["missing_reference"]
            else:
                status, reasons = await self._inspect(ctx, scope, ref)
                refs.append(ref)
            materials.append(
                {"kind": kind, "code": code, "id": str(ref.id) if ref else None, "status": status}
            )
            issues.extend({"kind": kind, "code": code, "reason": reason} for reason in reasons)
        if doc_id is not None:
            await self.store.set_refs(ctx, scope, doc_id, tuple(refs), self.clock.now())
        return {"materials": materials, "warnings": issues}
