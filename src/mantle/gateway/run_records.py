"""Take in what the experiment SDK writes in a command Mantle started (0023 §5).

The script appends records to a file; its device hands them on. Everything here belongs to the one
run the command was started for, whatever a record says, and each record goes the way the same
call over HTTP goes: metrics, configuration, checkpoints, results, and events with the project's
rules. Reading a part again changes nothing.
"""

import json
import logging
import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.fabric.links import DeviceLinks
from mantle.research.auto import Context, Engine
from mantle.research.events import Events, Goal
from mantle.research.runs import Runs
from mantle.substrate.background_protocol import BackgroundCommand, BackgroundStore, Read
from mantle.substrate.conversations_protocol import (
    ConversationNotFound,
    ConversationStore,
    MessageDraft,
    validate_content,
)
from mantle.substrate.experiments_protocol import (
    MAX_POINTS_PER_BATCH,
    METRIC_KEY,
    ExperimentChanges,
    ExperimentNotFound,
    InvalidMetrics,
    MetricPoint,
)
from mantle.substrate.research_events_protocol import Event, EventNotFound, InvalidEvent
from mantle.substrate.research_protocol import ResearchNotFound
from mantle.substrate.research_results_protocol import (
    InvalidResult,
    Result,
    ResultNotFound,
    ResultStore,
)
from mantle.substrate.research_runs_protocol import EndReason, InvalidRun, RunNotFound, redact

_LOG = logging.getLogger(__name__)
MAX_PARTS = 40
"""How much is read in one go; the rest follows in the next round."""
MAX_ALERTS = 20
_OWN = ("command", "git", "host", "gpus", "gpu_name", "note")
"""What Mantle saw itself when it started the command."""
_SAID_BY_SDK = frozenset(
    "exp.run." + kind
    for kind in (
        *("stage", "check", "error", "nonfinite", "custom", "best", "evaluated", "checkpoint"),
        *("plateau", "artifact", "phase", "resumed", "note", "alert", "attention"),
    )
)
_REFUSED = (
    EventNotFound, InvalidEvent, InvalidMetrics, InvalidResult, InvalidRun, RunNotFound,
    ResearchNotFound, ExperimentNotFound, ResultNotFound, KeyError, TypeError, ValueError,
)  # fmt: skip
_LEVEL = {"info": "提示", "warn": "提醒", "error": "报错"}


async def say_who_stopped(runs: Runs, ctx: TenantContext, row: BackgroundCommand) -> None:
    """Before the end counts, or the run would only say that it failed."""
    if row.stopped_by is None or row.run_id is None:
        return
    if row.stopped_by == "rule" and row.stop_rule_id is not None:
        note = f"{row.trend_metric} 在第 {row.best_step} 步后变差" if row.trend_metric else ""
        await runs.end(ctx, row.run_id, "stopped_by_rule", note, stop_rule_id=row.stop_rule_id)
        return
    by: EndReason = "stopped_by_user" if row.stopped_by == "user" else "stopped_by_bot"
    await runs.end(ctx, row.run_id, by)


@dataclass(slots=True)
class _Found:
    points: int = 0
    refused: int = 0
    goal: JsonObject | None = None
    alerts: list[str] = field(default_factory=list)
    asks: list[str] = field(default_factory=list)


def _text(value: object, limit: int = 500) -> str:
    return " ".join(str(value or "").replace("\x00", "").split())[:limit]


def _when(raw: object, now: datetime) -> datetime:
    try:
        said = datetime.fromisoformat(str(raw))
    except ValueError:
        return now
    return now if said.tzinfo is None or said > now else said


def points_of(rows: object, now: datetime) -> tuple[list[MetricPoint], int]:
    """``[step, at, {key: value}]`` as points, and how many were not usable."""
    found, bad = list[MetricPoint](), 0
    for row in rows if isinstance(rows, list) else []:
        if not (isinstance(row, list) and len(row) == 3 and isinstance(row[2], dict)):
            bad += 1
            continue
        step, at = row[0], _when(row[1], now)
        for key, value in row[2].items():
            if (
                type(step) is int
                and 0 <= step <= 2**62
                and METRIC_KEY.fullmatch(key)
                and isinstance(value, int | float)
                and math.isfinite(value)
            ):
                found.append(MetricPoint(key, step, float(value), at))
            else:
                bad += 1
    return found, bad


@dataclass(frozen=True, slots=True)
class RunRecords:
    links: DeviceLinks
    store: BackgroundStore
    engine: Engine
    events: Events
    results: ResultStore
    conversations: ConversationStore
    clock: Clock
    ids: IdSource

    async def read(
        self, ctx: TenantContext, row: BackgroundCommand
    ) -> tuple[BackgroundCommand, bool]:
        """Take in what is there, and say whether that was all. Raises what links raise."""
        for _ in range(MAX_PARTS):
            reply = await self.links.invoke(
                ctx.user_id,
                row.device_id,
                "background.records",
                {"id": str(row.id), "offset": row.records_at},
                run_id=self.ids(),
                timeout_s=30,
            )
            if not reply.ok and reply.error is not None and reply.error.code == "not_found":
                return row, True  # The device was set up anew. Nothing more will come.
            data = reply.data
            if not reply.ok or not isinstance(data, dict):
                return row, False
            after = data.get("next")
            if type(after) is not int or after <= row.records_at:
                return row, True
            found = await self.apply(ctx, row, str(data.get("text") or ""))
            told = await self._alert(ctx, row, found.alerts)
            saved = await self.store.record(
                ctx,
                row.id,
                Read(row.records_at, after, found.points, found.goal, told, tuple(found.asks[-5:])),
                self.clock.now(),
            )
            if saved is None:
                return row, False  # Somebody else reads it.
            row = saved
            if data.get("more") is not True:
                return row, True
        return row, False

    async def apply(self, ctx: TenantContext, row: BackgroundCommand, text: str) -> _Found:
        found = _Found()
        assert row.run_id is not None and row.scope_id is not None
        for line in text.splitlines():
            try:
                said = json.loads(line)
                await self._one(ctx, row, row.run_id, str(said["p"]), said["b"], found)
            except _REFUSED:
                found.refused += 1
        if found.refused:
            _LOG.info("Records of a run were not usable (%d)", found.refused)
        return found

    async def _one(
        self,
        ctx: TenantContext,
        row: BackgroundCommand,
        run_id: UUID,
        kind: str,
        body: Any,
        found: _Found,
    ) -> None:
        now, experiments, runs = self.clock.now(), self.events.experiments, self.engine.runs
        if kind == "metrics":
            points, bad = points_of(body, now)
            found.refused += bad
            for at in range(0, len(points), MAX_POINTS_PER_BATCH):
                part = points[at : at + MAX_POINTS_PER_BATCH]
                found.points += await experiments.log(ctx, run_id, part, now)
        elif kind == "run":
            await self._describe(ctx, row, run_id, body)
        elif kind == "register":
            info = await runs.store.get(ctx, run_id)
            said = {k: v for k, v in dict(body["snapshot"]).items() if k != "checkpoints"}
            kept = {k: v for k, v in info.snapshot.items() if k in _OWN or k not in said}
            await runs.register(
                ctx,
                run_id,
                variant_id=info.variant_id,
                snapshot={**said, **kept},
                launched_by=info.launched_by,
                queue_item_id=info.queue_item_id,
            )
        elif kind == "checkpoint":
            info = await runs.store.get(ctx, run_id)
            point = {k: body[k] for k in ("path", "step", "kind", "sha256") if k in body}
            known = info.snapshot.get("checkpoints")
            if point not in (known if isinstance(known, list) else []):
                await runs.checkpoint(ctx, run_id, cast(JsonObject, point))
        elif kind == "results":
            assert row.scope_id is not None
            rows = [
                Result(
                    self.ids(), row.scope_id, run_id, str(i["key"]), i["kind"], i["payload"],
                    dict(i.get("at") or {}),
                )
                for i in list(body["items"])[:50]
            ]  # fmt: skip
            await self.results.add(ctx, rows, now)
        elif kind == "end":
            # That it is over is known from the command. Only a rule's stop has more to say.
            if body.get("reason") == "stopped_by_rule":
                await runs.end(
                    ctx,
                    run_id,
                    "stopped_by_rule",
                    _text(body.get("note"), 2000),
                    stop_rule_id=UUID(str(body.get("stop_rule_id"))),
                )
        elif kind == "event":
            await self._event(ctx, row, run_id, body, found)
        else:
            found.refused += 1

    async def _describe(
        self, ctx: TenantContext, row: BackgroundCommand, run_id: UUID, body: Any
    ) -> None:
        """Configuration and summary. Name and status are Mantle's own here."""
        now = self.clock.now()
        config, summary = body.get("config"), body.get("summary")
        progress = summary.pop("_progress", None) if isinstance(summary, dict) else None
        if isinstance(progress, dict) and progress.get("unit") == "epoch":
            done, total = progress.get("done"), progress.get("total")
            if type(done) is int and 0 <= done < 2**31:
                known = total if type(total) is int and done <= total < 2**31 else row.epochs
                await self.store.reached(ctx, row.id, done, known, now)
        if len(json.dumps([config, summary])) > 128 * 1024:
            raise ValueError
        if config or summary:
            await self.events.experiments.update(
                ctx,
                run_id,
                ExperimentChanges(
                    config=redact(config) if isinstance(config, dict) and config else None,
                    summary=redact(summary) if isinstance(summary, dict) and summary else None,
                ),
                now,
            )

    async def _event(
        self, ctx: TenantContext, row: BackgroundCommand, run_id: UUID, body: Any, found: _Found
    ) -> None:
        kind, payload = str(body["kind"]), dict(body.get("payload") or {})
        if kind == "exp.run.finished":
            goal = body.get("goal")
            found.goal = goal if isinstance(goal, dict) else found.goal
        if kind not in _SAID_BY_SDK:
            return  # Beginning and end are told by Mantle itself.
        assert row.scope_id is not None
        got = await self.events.ingest(
            ctx,
            Event(
                UUID(str(body["id"])),
                row.scope_id,
                kind,
                "sdk",
                run_id,
                device_id=row.device_id,
                seq=int(body.get("seq") or 0),
                payload=redact(payload),
                created_at=_when(body.get("at"), self.clock.now()),
            ),
        )
        if not got.created:
            return
        if kind == "exp.run.alert" and (text := _text(payload.get("text"))):
            found.alerts.append(f"{_LEVEL.get(str(payload.get('level')), '提醒')}：{text}")
        if kind == "exp.run.attention" and (text := _text(payload.get("text"))):
            found.asks.append(text)
        await self._rules(ctx, Context(got.event, got.seen_before, got.last_run))

    async def _rules(self, ctx: TenantContext, context: Context) -> None:
        try:
            await self.engine.handle(ctx, context)
        except Exception as error:  # noqa: BLE001 - a rule must not hold up the numbers.
            _LOG.warning("Automatic handling failed (%s)", type(error).__name__)

    async def _alert(self, ctx: TenantContext, row: BackgroundCommand, texts: list[str]) -> int:
        """What the script tells the owner, in the chat it was started in. Its words stay outside
        text for every bot that reads along."""
        room = MAX_ALERTS - row.alerts
        if not texts or room <= 0 or row.conversation_id is None:
            return 0
        shown = texts[-min(3, room) :]
        lines = [f"「{row.label}」的训练代码：", *shown]
        if len(shown) < len(texts):
            lines.append(f"另有 {len(texts) - len(shown)} 条在运行的事件里。")
        content, plain = validate_content(
            [{"type": "notice", "level": "info", "text": "\n".join(lines)[:2000]}]
        )
        draft = MessageDraft(
            self.ids(),
            row.conversation_id,
            "system",
            None,
            "system",
            content,
            plain,
            trust="untrusted",
        )
        try:
            await self.conversations.post(ctx, draft, self.clock.now())
        except ConversationNotFound:
            return 0
        return len(shown)

    async def ending(self, ctx: TenantContext, row: BackgroundCommand) -> None:
        """Just before the end counts: why it ended is in the records, or known from who asked."""
        if row.records_open:
            await self.read(ctx, row)
        await say_who_stopped(self.engine.runs, ctx, row)

    async def close(self, ctx: TenantContext, row: BackgroundCommand) -> None:
        """The command is over and everything was read: tell the project's rules."""
        if row.run_id is None or row.scope_id is None:
            await self.store.recorded(ctx, row.id)
            return
        status = {"done": "finished", "lost": "crashed"}.get(row.status, "failed")
        runs = self.engine.runs
        await runs.close_from_experiment(ctx, row.run_id, status, "随命令结束")
        info = await runs.store.get(ctx, row.run_id)
        said = "stopped" if row.status == "stopped" else status
        goal, metric = row.goal or {}, (row.goal or {}).get("metric")
        notable = goal.get("notable")
        summary = await self.events.summary(
            ctx,
            row.run_id,
            Goal(
                metric[:128],
                "min" if goal.get("direction") == "min" else "max",
                float(notable) if isinstance(notable, int | float) else None,
            )
            if isinstance(metric, str)
            else None,
        )
        got = await self.events.ingest(
            ctx,
            Event(
                self.ids(),
                row.scope_id,
                "exp.run.finished",
                "server",
                row.run_id,
                device_id=row.device_id,
                payload={"status": said, "end_reason": info.end_reason, "summary": summary},
            ),
        )
        # Only now: a reader that dies on the way tells it again, and the event is merged.
        if await self.store.recorded(ctx, row.id) and got.created:
            await self._rules(ctx, Context(got.event))

    async def stops(self, ctx: TenantContext, rows: list[BackgroundCommand], grace_s: int) -> None:
        """Bring stops that a rule asked for and the owner approved to the script."""
        running = {row.run_id: row for row in rows if row.status == "running"}
        running.pop(None, None)
        if not running:
            return
        for stop in await self.engine.store.stops(ctx, states=("approved",)):
            row = running.get(stop.run_id)
            if row is None or stop.queue_item_id is not None:
                continue
            reply = await self.links.invoke(
                ctx.user_id,
                row.device_id,
                "background.stop",
                {"id": str(row.id), "grace_s": grace_s, "reason": stop.reason[:300]},
                run_id=self.ids(),
                timeout_s=30,
            )
            if reply.ok:
                await self.engine.store.set_stop(ctx, stop.id, "delivered", stop.version)
