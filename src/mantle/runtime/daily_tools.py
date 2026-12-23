"""``daily.capture``: a bot proposes a to-do, event, goal progress or memory for the user's inbox.

The tool never writes the target itself (m34 §3.4). The gateway injects ``submit``, which applies
the user's routing rules: most captures wait in the inbox; a rule the user allowed may accept or
ignore one. Content a run read from outside (mail, web, files) marks the capture untrusted, and
untrusted captures always wait for the user.
"""

import hashlib
from collections.abc import Awaitable, Callable, Mapping
from datetime import date, datetime, time, timedelta
from typing import cast
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import JsonValue

from mantle.core.protocol import IdSource
from mantle.core.tenancy import TenantContext
from mantle.substrate.captures_protocol import (
    CAPTURE_KINDS,
    Capture,
    CaptureKind,
    CaptureNotFound,
    CaptureSource,
    CaptureStore,
    InvalidCapture,
)
from mantle.substrate.collections_protocol import CollectionStore
from mantle.substrate.daily_protocol import PlannerStore, Todo

from .tools import Tool, ToolContext, ToolError, ToolResult

type Submit = Callable[[TenantContext, Capture], Awaitable[tuple[str, UUID | None]]]
"""Returns the outcome (``pending``, ``accepted`` or ``ignored``) and the capture id."""

_REPLIES = {
    "pending": "Saved to the user's inbox; it is added only after the user confirms.",
    "accepted": "Recorded: the user's rules accept this kind of capture without asking.",
    "ignored": "Not saved: the user asked to ignore captures like this one.",
}


def dedupe_key(bot: UUID, kind: str, text: str) -> str:
    digest = hashlib.sha256("".join(text.split()).casefold().encode()).hexdigest()[:24]
    return f"bot:{bot}:{kind}:{digest}"


def _cell(value: JsonValue) -> str:
    if isinstance(value, dict) and "amount" in value:
        return f"{value['amount']} {value.get('currency', '')}".strip()
    if isinstance(value, list):
        return "、".join(str(v) for v in value)
    return str(value)


type ZoneOf = Callable[[TenantContext], Awaitable[str]]
type Now = Callable[[], datetime]


def _due(todo: Todo, zone: ZoneInfo) -> str:
    if todo.due_at is None:
        return "无日期"
    local = todo.due_at.astimezone(zone)
    return local.strftime("%m-%d %H:%M") if todo.due_kind == "datetime" else local.strftime("%m-%d")


def _read_tools(
    planner: PlannerStore, captures: CaptureStore | None, zone_of: ZoneOf, now: Now
) -> list[Tool]:
    async def calendar(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        zone = ZoneInfo(await zone_of(call.tenant))
        today = now().astimezone(zone).date()
        try:
            first = date.fromisoformat(str(args["from"])) if args.get("from") else today
        except ValueError:
            raise ToolError("from must be an ISO date") from None
        days = int(cast(int, args.get("days", 1)))
        start = datetime.combine(first, time(0), zone)
        end = start + timedelta(days=days)
        events = await planner.events_between(call.tenant, start, end)
        todos = [
            t
            for t in await planner.todos(
                call.tenant, states=("open", "done"), due_before=end, limit=300
            )
            if t.due_at is not None and t.due_at >= start
        ]
        lines = [
            f"- {e.starts_at.astimezone(zone):%m-%d %H:%M}"
            + (f"–{e.ends_at.astimezone(zone):%H:%M}" if e.ends_at else "")
            + f" {e.title}"
            + (f" @{e.location}" if e.location else "")
            for e in events
        ]
        lines += [
            f"- 待办截止 {_due(t, zone)} {t.title}{' （已完成）' if t.state == 'done' else ''}"
            for t in todos
        ]
        head = f"{first.isoformat()} 起 {days} 天（{zone.key}）："
        return ToolResult(head + ("\n" + "\n".join(lines) if lines else " 没有安排。"))

    async def todos(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        zone = ZoneInfo(await zone_of(call.tenant))
        state = str(args.get("state", "open"))
        limit = int(cast(int, args.get("limit", 30)))
        found = await planner.todos(call.tenant, states=(state,), limit=limit)  # type: ignore[arg-type]
        start = datetime.combine(now().astimezone(zone).date(), time(0), zone)
        lines = [
            f"- [{'逾期' if t.state == 'open' and t.due_at is not None and t.due_at < start else t.state}]"
            f" {t.title}（{_due(t, zone)}，优先级 {t.priority}）"
            for t in found
        ]
        return ToolResult("\n".join(lines) or "没有待办。")

    async def inbox(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        assert captures is not None
        limit = int(cast(int, args.get("limit", 20)))
        found = await captures.captures(call.tenant, now(), limit=limit)
        lines = [f"- [{c.kind}] {c.text}" for c in found]
        return ToolResult(
            f"收件箱里有 {len(found)} 条等确认：\n" + "\n".join(lines)
            if lines
            else "收件箱是空的。"
        )

    tools = [
        Tool(
            "daily.calendar.list",
            "The user's calendar: events and to-do deadlines for a few days, in their time zone.",
            {
                "type": "object",
                "properties": {
                    "from": {"type": "string", "minLength": 10, "maxLength": 10},
                    "days": {"type": "integer", "minimum": 1, "maximum": 14},
                },
                "additionalProperties": False,
            },
            "read",
            calendar,
        ),
        Tool(
            "daily.todos.list",
            "The user's to-dos (open by default, or done).",
            {
                "type": "object",
                "properties": {
                    "state": {"type": "string", "enum": ["open", "done"]},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                },
                "additionalProperties": False,
            },
            "read",
            todos,
        ),
    ]
    if captures is not None:
        tools.append(
            Tool(
                "daily.inbox.list",
                "What waits in the user's daily inbox for confirmation.",
                {
                    "type": "object",
                    "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50}},
                    "additionalProperties": False,
                },
                "read",
                inbox,
            )
        )
    return tools


def build_daily_tools(
    *,
    submit: Submit,
    ids: IdSource,
    collections: CollectionStore | None = None,
    planner: PlannerStore | None = None,
    captures: CaptureStore | None = None,
    zone_of: ZoneOf | None = None,
    now: Now | None = None,
) -> list[Tool]:
    async def query(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        """Rows of collections the user lets this bot read; private fields never appear."""
        assert collections is not None
        readable = [
            c for c in await collections.collections(call.tenant) if c.readers.allows(call.bot.id)
        ]
        wanted = args.get("collection")
        if not wanted:
            names = "\n".join(
                f"- {c.key}: {c.name} ({c.row_count} rows) — fields: "
                + ", ".join(f.label for f in c.fields if not f.private)
                for c in readable
            )
            return ToolResult(names or "The user has not shared any collection with you.")
        found = next((c for c in readable if c.key == wanted), None)
        if found is None:
            raise ToolError("No such collection, or the user has not shared it with you")
        text = str(args["text"]) if args.get("text") else None
        limit = int(cast(int, args.get("limit", 20)))
        rows = await collections.rows_for_bots(call.tenant, found.id, text=text, limit=limit)
        shown = [f for f in found.fields if not f.private]
        lines = [
            "- "
            + "; ".join(f"{f.label}: {_cell(r.values[f.key])}" for f in shown if f.key in r.values)
            for r in rows
        ]
        return ToolResult(f"{found.name}:\n" + ("\n".join(lines) or "(no rows)"))

    async def capture(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        kind = cast(CaptureKind, args["kind"])
        text = str(args["text"])
        proposal = args.get("proposal")
        if not isinstance(proposal, dict):
            raise ToolError("proposal must be an object")
        conversation = call.task.conversation_id
        draft = Capture(
            ids(),
            kind,
            text,
            proposal,
            CaptureSource(
                "conversation" if conversation else "workspace",
                str(conversation) if conversation else f"run:{call.run.id}",
                f"和{call.bot.name}的对话"[:80] if conversation else call.bot.name[:80],
            ),
            quote=str(args["quote"]) if args.get("quote") else None,
            bot_id=call.bot.id,
            trust="internal" if call.trust != "untrusted" else "untrusted",
            explicit=bool(args.get("explicit", False)) and call.trust != "untrusted",
            dedupe_key=dedupe_key(call.bot.id, kind, text),
        )
        try:
            outcome, _ = await submit(call.tenant, draft)
        except InvalidCapture as error:
            raise ToolError(f"Invalid capture field: {error}") from None
        except CaptureNotFound:
            raise ToolError("The capture refers to something that does not exist") from None
        except LookupError:
            raise ToolError("The goal, milestone or key result does not exist") from None
        return ToolResult(_REPLIES.get(outcome, _REPLIES["pending"]))

    return [
        Tool(
            "daily.capture",
            "Put something the user mentioned into their daily inbox for confirmation: a to-do,"
            " a calendar event, progress on one of their goals, or a fact worth remembering."
            " Use it when the user says something actionable in passing (「对了，周五要交台账」)."
            " Set explicit=true only when the user plainly asked you to record it (「记一下…」)."
            " Dates are ISO (2026-12-24 or 2026-12-24T15:00); times without a zone are the"
            " user's local time.",
            {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": cast(list[JsonValue], list(CAPTURE_KINDS))},
                    "text": {"type": "string", "minLength": 1, "maxLength": 300},
                    "quote": {"type": "string", "maxLength": 300},
                    "explicit": {"type": "boolean"},
                    "proposal": {
                        "type": "object",
                        "description": "todo: {title, due?, priority? 1-3, goal_id?};"
                        " event: {title, start, end?, all_day?, location?, kind?};"
                        " goal_progress: {goal_id, milestone_id | key_result_id, delta, note?};"
                        " memory: {text, kind? fact|preference|decision|procedure};"
                        " row: {collection: key, values: {field_key: value}} (see"
                        " daily.collection.query for keys; private fields are entered by the"
                        " user only)",
                    },
                },
                "required": ["kind", "text", "proposal"],
                "additionalProperties": False,
            },
            "record.write",
            capture,
        ),
        *(
            [
                Tool(
                    "daily.collection.query",
                    "Read the user's own tables (contacts, profile, accounts, reading list…) that"
                    " they shared with you. Without a collection, lists what you may read.",
                    {
                        "type": "object",
                        "properties": {
                            "collection": {"type": "string", "maxLength": 40},
                            "text": {"type": "string", "maxLength": 100},
                            "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                        },
                        "additionalProperties": False,
                    },
                    "read",
                    query,
                )
            ]
            if collections is not None
            else []
        ),
        *(
            _read_tools(planner, captures, zone_of, now)
            if planner is not None and zone_of is not None and now is not None
            else []
        ),
    ]
