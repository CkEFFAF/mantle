"""The M2 core tools: memory, records, references, task progress and asking the user."""

import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from typing import cast
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import content_trust, external_sources, origin
from mantle.substrate.context_protocol import SENSITIVE_NOTICE, ContextPiece, RecallSelection
from mantle.substrate.memory_protocol import (
    MEMORY_KINDS,
    Embedding,
    InvalidMemory,
    MemoryDraft,
    MemoryKind,
    MemoryStore,
    RecallQuery,
)
from mantle.substrate.records_protocol import (
    PROJECT_TYPE,
    InvalidRecord,
    RecordConflict,
    RecordDraft,
    RecordForbidden,
    RecordNotFound,
    RecordQuery,
    RecordStore,
)
from mantle.substrate.refs_protocol import RefStore
from mantle.substrate.tasks_protocol import TaskChanges, TaskConflict, TaskStore
from mantle.substrate.workspaces_protocol import WorkspaceStore

from .memory_defaults import bind_memory, verify_memory
from .progress import MAX_MINUTES, MAX_STEPS, reported
from .tools import Tool, ToolContext, ToolError, ToolResult

_UUID: dict[str, JsonValue] = {"type": "string", "minLength": 36, "maxLength": 36}
_RECORD_TYPES: list[JsonValue] = ["note", "todo", "bookmark", "decision", "item"]
_MEMORY_KINDS: list[JsonValue] = list(MEMORY_KINDS)


def _uuid(value: object) -> UUID:
    try:
        return UUID(str(value))
    except ValueError:
        raise ToolError("Expected an id") from None


def _text(value: JsonValue) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def build_core_tools(
    *,
    memory: MemoryStore,
    records: RecordStore,
    refs: RefStore,
    tasks: TaskStore,
    clock: Clock,
    ids: IdSource,
    workspaces: WorkspaceStore | None = None,
    embed_query: Callable[[TenantContext, str], Awaitable[Embedding | None]] | None = None,
    sensitive_recall: Callable[[ToolContext, str, Embedding | None], Awaitable[bool]] | None = None,
    context_recall: Callable[[ToolContext, Mapping[str, JsonValue]], Awaitable[ToolResult]]
    | None = None,
) -> list[Tool]:
    async def prepare_recall(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolContext:
        return await bind_memory(workspaces, call, args, write=False)

    async def prepare_remember(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolContext:
        if str(args.get("project", "")).startswith("group:"):
            raise ToolError("The bot cannot write to that scope")
        return await bind_memory(workspaces, call, args, write=True)

    async def recall(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        if context_recall is not None:
            result = await context_recall(call, args)
            await verify_memory(workspaces, call, args, write=False)
            return result
        personal = f"user:{call.tenant.user_id}"
        scopes = (call.bot.scope_id, *call.bot.projects, personal)
        limit = int(cast(int, args.get("limit", 5)))
        try:
            lookup = RecallQuery(
                scopes[:16], str(args["query"]), limit=limit, bot_id=call.bot.id, run_id=call.run.id
            )
            if embed_query is not None:
                lookup = replace(lookup, embedding=await embed_query(call.tenant, lookup.text))
            now = clock.now()
            if call.memory_roots is None:
                found = await memory.recall(call.tenant, lookup, now)
            else:
                # RecallQuery's descendant flag applies to every path. Keep the
                # personal root exact or sibling projects could enter ranking.
                found = await memory.recall(
                    call.tenant, replace(lookup, scopes=(personal,), descendants=False), now
                )
                roots = call.memory_roots
                for i in range(0, len(roots), 16):
                    found.extend(
                        await memory.recall(
                            call.tenant, replace(lookup, scopes=roots[i : i + 16]), now
                        )
                    )
                found.sort(key=lambda row: (-row.score, row.item.id))
                found = found[:limit]
        except InvalidMemory:
            raise ToolError("The query is empty or too long") from None
        pending = sensitive_recall is not None and await sensitive_recall(
            call, lookup.text, lookup.embedding
        )
        await verify_memory(workspaces, call, args, write=False)
        visible = [
            entry.item
            for entry in found
            if call.readable(entry.item.scope_id)
            and (
                call.memory_roots is None
                or entry.item.scope_id == personal
                or any(
                    entry.item.scope_id == root or entry.item.scope_id.startswith(root + "/")
                    for root in call.memory_roots
                )
            )
        ]
        lines = [f"- [{item.kind}] {item.content} (id {item.id})" for item in visible]
        if pending:
            lines.append(SENSITIVE_NOTICE)
        sources = tuple(
            f"memory:{item.id}"
            for item in visible
            if content_trust(item.trust, item.provenance, reader=call.tenant.user_id) == "untrusted"
        )
        return ToolResult(
            "\n".join(lines) or "Nothing relevant is remembered.",
            external_sources=tuple(
                tag for item in visible for tag in external_sources(item.provenance)
            ),
            trust="untrusted" if sources else "internal",
            references=sources,
            recall=RecallSelection(
                tuple(
                    ContextPiece(
                        item.id,
                        item.scope_id,
                        item.kind,
                        item.content,
                        f"memory:{item.id}",
                        content_trust(item.trust, item.provenance, reader=call.tenant.user_id),
                        item.updated_at,
                        tier=item.visible_tier(call.tenant.user_id),
                        valid_until=item.valid_until,
                        external_sources=external_sources(item.provenance),
                    )
                    for item in visible
                ),
                False,
                bot_id=call.bot.id,
                run_id=call.run.id,
                sensitive_pending=pending,
            ),
        )

    async def remember(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        await verify_memory(workspaces, call, args, write=True)
        scope = str(args.get("project") or call.memory_target or call.bot.scope_id)
        if call.memory_target and scope != call.bot.scope_id and not call.permission_checked:
            raise ToolError("Project memory defaults require a permission check")
        if args["kind"] == "knowledge":
            raise ToolError("Knowledge is maintained by the learning workspace")
        if scope.startswith("group:") or not call.writable(scope):
            raise ToolError("The bot cannot write to that scope")
        draft = MemoryDraft(
            ids(),
            scope,
            cast(MemoryKind, args["kind"]),
            str(args["content"]),
            trust=call.trust,
            provenance=origin("bot", f"run:{call.run.id}", bot_id=call.bot.id),
            authority_bot_id=call.bot.id,
        )
        try:
            item = await memory.remember(call.tenant, draft, clock.now(), work=call.work)
        except InvalidMemory:
            raise ToolError("The memory is not valid") from None
        return ToolResult(f"Remembered as {item.id}.")

    async def query(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        types = (str(args["type"]),) if args.get("type") else ()
        text = str(args["text"]) if args.get("text") else None
        limit = int(cast(int, args.get("limit", 10)))
        project = args.get("project")
        if project is not None and not call.readable(str(project)):
            raise ToolError("The bot cannot read that project")
        targets = (
            [(str(project), str(project) != f"user:{call.tenant.user_id}")]
            if project is not None
            else [
                (f"user:{call.tenant.user_id}", False),
                (call.bot.scope_id, True),
                *((p, True) for p in call.bot.projects),
            ]
        )
        found = []
        for scope, below in targets:
            try:
                found += await records.query(
                    call.tenant,
                    RecordQuery(scope, below, types, (), None, limit, text),
                )
            except (InvalidRecord, RecordNotFound):
                continue
        found.sort(key=lambda record: record.updated_at, reverse=True)
        visible = [record for record in found if call.readable(record.scope_id)][:limit]
        lines = [
            f"- {r.id} [{r.type}] {r.title} (version {r.version}, scope {r.scope_id})"
            for r in visible
        ]
        sources = tuple(
            f"record:{record.id}"
            for record in visible
            if content_trust(record.trust, record.provenance, reader=call.tenant.user_id)
            == "untrusted"
        )
        return ToolResult(
            "\n".join(lines) or "No records match.",
            external_sources=tuple(
                tag for item in visible for tag in external_sources(item.provenance)
            ),
            trust="untrusted" if sources else "internal",
            references=sources,
        )

    async def get(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        record = await records.get(call.tenant, _uuid(args["id"]))
        if record is None or not call.readable(record.scope_id):
            raise ToolError("No such record")
        return ToolResult(
            _text(
                {
                    "id": str(record.id),
                    "type": record.type,
                    "title": record.title,
                    "version": record.version,
                    "scope_id": record.scope_id,
                    "body": record.body,
                }
            ),
            trust=content_trust(record.trust, record.provenance, reader=call.tenant.user_id),
            references=(f"record:{record.id}",),
            external_sources=external_sources(record.provenance),
        )

    async def put(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        body = cast(JsonObject, args["body"])
        provenance = origin("bot", f"run:{call.run.id}", bot_id=call.bot.id)
        try:
            if args.get("id") is not None:
                record_id = _uuid(args["id"])
                current = await records.get(call.tenant, record_id, work=call.work)
                if (
                    current is None
                    or current.type == PROJECT_TYPE
                    or not call.writable(current.scope_id)
                ):
                    raise ToolError("No such record")
                version = int(cast(int, args.get("version", current.version)))
                saved = await records.update(
                    call.tenant,
                    record_id,
                    body,
                    version,
                    clock.now(),
                    work=call.work,
                    trust=call.trust,
                    provenance=provenance,
                )
            else:
                scope = str(args.get("project") or call.bot.scope_id)
                if not call.writable(scope):
                    raise ToolError("The bot cannot write to that scope")
                if not args.get("type"):
                    raise ToolError("A record type is required when creating a record")
                draft = RecordDraft(
                    ids(),
                    scope,
                    str(args["type"]),
                    body,
                    trust=call.trust,
                    provenance=provenance,
                )
                saved = await records.create(call.tenant, draft, clock.now(), work=call.work)
        except InvalidRecord:
            raise ToolError("The record body does not match its type") from None
        except RecordConflict:
            raise ToolError("The record changed; read it again before writing") from None
        except (RecordNotFound, RecordForbidden):
            raise ToolError("No such record") from None
        return ToolResult(f"Saved {saved.id} (version {saved.version}).")

    async def open_ref(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        ref = await refs.get(call.tenant, _uuid(args["id"]))
        if ref is None or not call.readable(ref.scope_id):
            raise ToolError("No such reference")
        snapshot = ref.snapshot
        if ref.kind == "memory":
            item = await memory.get(
                call.tenant, _uuid(ref.target_id), bot_id=call.bot.id, run_id=call.run.id
            )
            if (
                item is None
                or item.status != "active"
                or not call.readable(item.scope_id)
                or (item.valid_until is not None and item.valid_until <= clock.now())
            ):
                raise ToolError("No such reference")
            # A reference snapshot can retain private text from an earlier version.
            # Return only the current link. Content goes through scoped recall.
            snapshot = {}
        return ToolResult(
            _text({"id": str(ref.id), "kind": ref.kind, "target": ref.target_id, **snapshot}),
            trust="untrusted",
            references=(f"ref:{ref.id}",),
            external_sources=("web:source",) if ref.kind == "url" else (),
        )

    async def update_task(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        current = await tasks.get(call.tenant, call.task.id, work=call.work)
        if current is None:
            raise ToolError("The task is gone")
        progress = args.get("progress")
        changes = TaskChanges(
            title=str(args["title"]) if args.get("title") else None,
            description=str(args["description"]) if args.get("description") else None,
            progress=reported(current.progress, progress, clock.now())
            if isinstance(progress, dict)
            else None,
        )
        try:
            await tasks.update(
                call.tenant, current.id, changes, current.version, clock.now(), work=call.work
            )
        except TaskConflict:
            raise ToolError("The task changed; try again") from None
        return ToolResult("Task updated.")

    async def ask_user(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        question = str(args["question"]).strip()
        given = args.get("options")
        lines = (
            [" ".join(str(option).split()) for option in given] if isinstance(given, list) else []
        )
        options = tuple(dict.fromkeys(line for line in lines if line))
        if not question:
            raise ToolError("The question is empty")
        return ToolResult(
            "Waiting for the user's answer.",
            question="\n".join((question, *(f"- {option}" for option in options))),
            options=options,
        )

    recall_fields: dict[str, JsonValue] = {
        "query": {"type": "string", "minLength": 1, "maxLength": 2000},
        "limit": {"type": "integer", "minimum": 1, "maximum": 20},
    }
    if context_recall is not None:
        recall_fields.update(
            {
                "scope": {"type": "string", "minLength": 1, "maxLength": 1024},
                "kinds": {
                    "type": "array",
                    "uniqueItems": True,
                    "items": {"type": "string", "enum": [*_MEMORY_KINDS, "episode"]},
                },
                "since": {"type": "string", "description": "Inclusive timestamp with a time zone"},
                "until": {"type": "string", "description": "Exclusive timestamp with a time zone"},
                "include_archived": {"type": "boolean"},
            }
        )
    return [
        Tool(
            "memory.recall",
            "Find what is remembered about a question in the bot's scopes and the user's.",
            {
                "type": "object",
                "properties": recall_fields,
                "required": ["query"],
                "additionalProperties": False,
            },
            "read",
            recall,
            prepare_context=prepare_recall,
        ),
        Tool(
            "memory.remember",
            "Remember a fact, preference, decision, procedure, result or todo.",
            {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": [k for k in _MEMORY_KINDS if k != "knowledge"],
                    },
                    "content": {"type": "string", "minLength": 1, "maxLength": 4000},
                    "project": {"type": "string", "maxLength": 1024},
                },
                "required": ["kind", "content"],
                "additionalProperties": False,
            },
            "memory.write",
            remember,
            prepare_context=prepare_remember,
        ),
        Tool(
            "records.query",
            "List records by type or text in the bot's scope, its projects and the user root.",
            {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": _RECORD_TYPES},
                    "text": {"type": "string", "maxLength": 500},
                    "project": {"type": "string", "maxLength": 1024},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                },
                "additionalProperties": False,
            },
            "read",
            query,
        ),
        Tool(
            "records.get",
            "Read one record with its body.",
            {
                "type": "object",
                "properties": {"id": _UUID},
                "required": ["id"],
                "additionalProperties": False,
            },
            "read",
            get,
        ),
        Tool(
            "records.put",
            "Create a record, or update one by id with the version you read.",
            {
                "type": "object",
                "properties": {
                    "id": _UUID,
                    "version": {"type": "integer", "minimum": 1},
                    "type": {"type": "string", "enum": _RECORD_TYPES},
                    "project": {"type": "string", "maxLength": 1024},
                    "body": {"type": "object"},
                },
                "required": ["body"],
                "additionalProperties": False,
            },
            "record.write",
            put,
        ),
        Tool(
            "refs.open",
            "Open a pinned or shared reference by id.",
            {
                "type": "object",
                "properties": {"id": _UUID},
                "required": ["id"],
                "additionalProperties": False,
            },
            "read",
            open_ref,
        ),
        Tool(
            "tasks.update",
            "Tell the user how far this task is and when it will be done; they see it live. For work"
            " longer than about two minutes, call it first with the steps and minutes_left, then"
            " whenever a step ends or the estimate changes. Send the whole list of steps each time,"
            " one of them doing, in the user's language. Can also change the title or description.",
            {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "minLength": 1, "maxLength": 200},
                    "description": {"type": "string", "maxLength": 20000},
                    "progress": {
                        "type": "object",
                        "properties": {
                            "percent": {"type": "integer", "minimum": 0, "maximum": 100},
                            "stage": {"type": "string", "maxLength": 200},
                            "next": {"type": "string", "maxLength": 500},
                            "steps": {
                                "type": "array",
                                "maxItems": MAX_STEPS,
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "title": {
                                            "type": "string",
                                            "minLength": 1,
                                            "maxLength": 200,
                                        },
                                        "state": {
                                            "type": "string",
                                            "enum": ["todo", "doing", "done"],
                                        },
                                    },
                                    "required": ["title", "state"],
                                    "additionalProperties": False,
                                },
                            },
                            "minutes_left": {
                                "type": "integer",
                                "minimum": 0,
                                "maximum": MAX_MINUTES,
                            },
                        },
                        "additionalProperties": False,
                    },
                },
                "additionalProperties": False,
            },
            "task.write",
            update_task,
        ),
        Tool(
            "ask_user",
            "Ask the user a question and wait for the answer before going on. Use this whenever you"
            " need a decision or permission, instead of ending your reply with a question. Give the"
            " likely answers as options, best first: the user picks one with a tap, or writes their"
            " own. Keep the question short; explain the details in your reply before calling.",
            {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "minLength": 1, "maxLength": 2000},
                    "options": {
                        "type": "array",
                        "items": {"type": "string", "maxLength": 200},
                        "maxItems": 8,
                    },
                },
                "required": ["question"],
                "additionalProperties": False,
            },
            "ask",
            ask_user,
        ),
    ]
