"""One bot passes work to another member of the same chat and hears back (0015 §4)."""

from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, replace
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel, external_text
from mantle.substrate.bots_protocol import Bot, BotStore
from mantle.substrate.conversations_protocol import Conversation, ConversationStore
from mantle.substrate.device_access_protocol import operation_fingerprint
from mantle.substrate.handoff_documents_protocol import (
    MAX_DOCUMENT_CHARS,
    HandoffDocument,
    HandoffDocumentStore,
)
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.run_limits_protocol import RANGES, RunLimits, RunLimitStore
from mantle.substrate.tasks_protocol import (
    CONTINUES,
    HANDOFF_REPLY_SOURCE,
    HANDOFF_SOURCE,
    REPLY_ID,
    TEAM,
    TERMINAL,
    Task,
    TaskDraft,
    TaskFilter,
    TaskNotFound,
    TaskStore,
)
from mantle.substrate.teams_protocol import (
    LATE,
    LATE_ID,
    RESULTS,
    Team,
    team_members,
    team_of,
)

from .followups import latest_of_topic
from .group_chat import find_mentions
from .tools import HANDOFF, HANDOFF_READ, Tool, ToolContext, ToolError, ToolResult

type RunTransaction = Callable[[TenantContext], AbstractAsyncContextManager[UnitOfWork]]

INLINE_CHARS = 1200
"""Longer text travels as a document. Short enough never to be condensed on its way (m13)."""
_PREVIEW_CHARS = 500
PAGE_BYTES = 30_000
"""One page of a document, after escaping, stays below every limit on a tool result."""
MAX_REQUEST_CHARS = 20_000
MAX_TEXT_CHARS = 40_000
"""With three documents an approval can still seal the whole call."""


def _pack(
    text: str, whole: str, extra: Sequence[tuple[str, str]], ids: IdSource
) -> tuple[str, list[tuple[UUID, str, str]]]:
    """The words for the task and the documents that go with it. Nothing is cut away."""
    named = [*extra]
    if len(text) > INLINE_CHARS:
        named.insert(0, (whole, text))
        text = f"{text[:_PREVIEW_CHARS]}…\n（开头摘录，全文见附件）"
    documents = [(ids(), name, body) for name, body in named]
    if documents:
        text += f"\n\n附件原文（用 {HANDOFF_READ} 读取）：" + "".join(
            f"\n- 《{name}》（{len(body)} 字）· {key}" for key, name, body in documents
        )
    return text, documents


async def _attach(
    store: HandoffDocumentStore,
    ctx: TenantContext,
    task_id: UUID,
    documents: list[tuple[UUID, str, str]],
    trust: TrustLevel,
    clock: Clock,
    work: UnitOfWork,
) -> None:
    for key, name, body in documents:
        await store.add(
            ctx, HandoffDocument(key, task_id, name, body, trust, clock.now()), work=work
        )


async def _members(bots: BotStore, ctx: TenantContext, chat: Conversation) -> list[Bot]:
    return [b for b in [await bots.get(ctx, key) for key in chat.bot_ids] if b is not None]


def roster_note(bot: Bot, members: list[Bot]) -> str:
    """Tells a bot in a group who else is there."""
    others = [f"{b.name} (@{b.slug})" for b in members if b.id != bot.id and b.status == "active"]
    if not others:
        return ""
    return (
        "Other bots in this chat: " + ", ".join(others) + ". When a part of the work is theirs, "
        f"pass it on with {HANDOFF} instead of doing it yourself or asking the user to relay it."
    )


def build_handoff_tool(
    *,
    tasks: TaskStore,
    bots: BotStore,
    conversations: ConversationStore,
    ids: IdSource,
    clock: Clock,
    documents: HandoffDocumentStore,
    transaction: RunTransaction,
    run_limits: RunLimitStore | None = None,
) -> Tool:
    async def hand_off(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        # The task and its documents are saved together or not at all.
        if call.work is not None:
            return await pass_on(call, call.work, args)
        async with transaction(call.tenant) as work:
            return await pass_on(replace(call, work=work), work, args)

    async def pass_on(
        call: ToolContext, work: UnitOfWork, args: Mapping[str, JsonValue]
    ) -> ToolResult:
        ctx, task = call.tenant, call.task
        chat = (
            None
            if task.conversation_id is None
            else await conversations.get(ctx, task.conversation_id, work=call.work)
        )
        if chat is None or chat.archived_at is not None or call.bot.id not in chat.bot_ids:
            raise ToolError("Handing work over needs a group chat")
        others = [
            b
            for b in await _members(bots, ctx, chat)
            if b.id != call.bot.id and b.status == "active"
        ]
        if not others:
            raise ToolError("There is no other bot in this chat")
        named = find_mentions("@" + str(args["to"]).strip().lstrip("@＠"), others).bots
        if len(named) != 1:
            raise ToolError("Choose one of: " + ", ".join(f"{b.name} ({b.slug})" for b in others))
        target, request = named[0], str(args["request"]).strip()
        if not request:
            raise ToolError("Say what the other bot should do")
        root = str(task.created_by.get("root") or task.id)
        chain = [
            other
            for other in await tasks.list_tasks(ctx, TaskFilter(conversation_id=chat.id), limit=200)
            if other.created_by.get("source") == HANDOFF_SOURCE
            and other.created_by.get("root") == root
        ]
        materials = args.get("materials")
        lines = [request]
        if isinstance(materials, list) and materials:
            lines += ["", "资料：", *(f"- {item}" for item in materials)]
        given = args.get("documents")
        extra = [
            (" ".join(str(item["name"]).split()) or "附件", str(item["text"]))
            for item in (given if isinstance(given, list) else [])
            if isinstance(item, dict)
        ]
        if any("\x00" in name + body or not body.strip() for name, body in extra):
            raise ToolError("Every document needs plain text")
        content: JsonObject = {"text": "\n".join(lines), "documents": [[n, b] for n, b in extra]}
        digest = operation_fingerprint(content)
        description, attached = _pack("\n".join(lines), "完整要求", extra, ids)
        if any(
            other.bot_id == target.id
            and other.created_by.get("digest") == digest
            and other.status in ("queued", "running", "waiting", "paused")
            for other in chain
        ):
            return ToolResult(f"{target.name} already has this request.")
        limits = await run_limits.get(ctx, work=call.work) if run_limits else RunLimits()
        if len(chain) >= limits.handoffs:
            raise ToolError(
                "Too many handoffs came from one request. Tell the user where it stands."
            )
        tainted = call.trust == "untrusted" or bool(call.tainted_by)
        team = team_members(task)
        leads = bool(team) and team[0] == call.bot.id
        # The lead of a team merges, so it hears about every part.
        report = leads or args.get("report_back", True) is not False
        trust: TrustLevel = "untrusted" if tainted else "internal"
        key = ids()
        # Work handed back to the same bot within one request is the same piece of work.
        done = next((o for o in chain if o.bot_id == target.id and o.status in TERMINAL), None)
        try:
            await tasks.create(
                ctx,
                TaskDraft(
                    key,
                    target.id,
                    request.split("\n", 1)[0][:200],
                    {
                        "kind": "bot",
                        "id": str(call.bot.id),
                        "source": HANDOFF_SOURCE,
                        "trust": trust,
                        "digest": digest,
                        "root": root,
                        "from_task": str(task.id),
                        CONTINUES: None if done is None else str(done.id),
                        **({REPLY_ID: str(ids())} if report else {}),
                        **({TEAM: [str(member) for member in team]} if team else {}),
                        **({LATE_ID: str(ids())} if leads else {}),
                    },
                    description,
                    scope_id=task.scope_id,
                    conversation_id=chat.id,
                    parent_id=task.id,
                ),
                clock.now(),
                work=work,
            )
            await _attach(documents, ctx, key, attached, trust, clock, work)
        except TaskNotFound:
            raise ToolError("That bot is not available") from None
        return ToolResult(
            f"Handed to {target.name}. "
            + (
                "You will be woken once, with every result, when all parts are handed back. Hand "
                "out the other parts that can start now, do your own, then stop."
                if leads
                else "You will be woken with the result; do not wait or redo it."
                if report
                else "The result will not come back to you."
            )
            + " The chat already shows the user this exchange: do not announce it or name this "
            "tool. Go on with what is left, or close in a few words."
        )

    return Tool(
        HANDOFF,
        "Pass a piece of work to another bot in this chat. Returns at once. The other bot does "
        "not see your work: include everything it needs. Put a long plan, code or a patch in "
        "documents, where it is kept word for word; give ids or file paths for what is already "
        "saved. It uses its own permissions.",
        {
            "type": "object",
            "properties": {
                "to": {"type": "string", "minLength": 1, "maxLength": 81},
                "request": {"type": "string", "minLength": 1, "maxLength": MAX_REQUEST_CHARS},
                "materials": {
                    "type": "array",
                    "maxItems": 10,
                    "items": {"type": "string", "minLength": 1, "maxLength": 300},
                    "description": "Record, run, document or message ids, or file paths",
                },
                "documents": {
                    "type": "array",
                    "maxItems": 3,
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "minLength": 1, "maxLength": 200},
                            "text": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": MAX_TEXT_CHARS,
                            },
                        },
                        "required": ["name", "text"],
                        "additionalProperties": False,
                    },
                    "description": "Long texts the other bot reads in full",
                },
                "report_back": {
                    "type": "boolean",
                    "description": "Wake me with the result when it is done (default true)",
                },
            },
            "required": ["to", "request"],
            "additionalProperties": False,
        },
        "task.write",
        hand_off,
    )


def build_handoff_reader(*, tasks: TaskStore, documents: HandoffDocumentStore) -> Tool:
    async def reachable(call: ToolContext, task_id: UUID) -> bool:
        """This task's own documents, or those of the work it came from in the same chat."""
        current: Task | None = call.task
        for _ in range(2 * RANGES["handoffs"].most + 1):
            if current is None or current.conversation_id != call.task.conversation_id:
                return False
            if current.id == task_id:
                return True
            if current.parent_id is None:
                return False
            current = await tasks.get(call.tenant, current.parent_id)
        return False

    async def read(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        try:
            key = UUID(str(args["document"]))
        except ValueError:
            raise ToolError("Give the id of the document") from None
        found = await documents.get(call.tenant, key)
        if (
            found is None
            or call.task.conversation_id is None
            or not await reachable(call, found.task_id)
        ):
            raise ToolError("No such document in this work")
        raw = args.get("offset")
        start = raw if isinstance(raw, int) else 0
        if start and start >= len(found.body):
            raise ToolError(f"The document has {len(found.body)} characters")
        page = found.body[start : start + PAGE_BYTES]
        while len(external_text(page, "untrusted", "document").encode()) > PAGE_BYTES:
            page = page[: len(page) * 3 // 4]
        end = start + len(page)
        more = f"; continue with offset {end}" if end < len(found.body) else "; this is the end"
        return ToolResult(
            f"[{found.name}: characters {start} to {end} of {len(found.body)}{more}]\n{page}",
            trust=found.trust,
            references=(f"task:{found.task_id}",),
        )

    return Tool(
        HANDOFF_READ,
        "Read a document that came with work another bot handed you or gave back, word for word. "
        "Long documents come in pages.",
        {
            "type": "object",
            "properties": {
                "document": {"type": "string", "minLength": 36, "maxLength": 36},
                "offset": {"type": "integer", "minimum": 0},
            },
            "required": ["document"],
            "additionalProperties": False,
        },
        "read",
        read,
        verbatim=True,
    )


@dataclass(frozen=True, slots=True)
class HandoffReplies:
    """Wakes the bot that handed work over. Runs from a durable job, so it may repeat."""

    tasks: TaskStore
    bots: BotStore
    conversations: ConversationStore
    clock: Clock
    documents: HandoffDocumentStore
    ids: IdSource
    transaction: RunTransaction

    async def deliver(self, ctx: TenantContext, task_id: UUID) -> bool:
        task = await self.tasks.get(ctx, task_id)
        if task is None or task.conversation_id is None:
            return False
        if not team_members(task):
            return await self._one(ctx, task)
        rows = await self.tasks.list_tasks(
            ctx, TaskFilter(conversation_id=task.conversation_id), limit=200
        )
        team = team_of(rows, task)
        if team is None or team.stopped:
            return False
        if task.created_by.get("id") != str(team.lead) and await self._one(ctx, task):
            return True
        return await self._together(ctx, team)

    async def _listening(
        self, ctx: TenantContext, conversation_id: UUID, bot_id: UUID
    ) -> tuple[Conversation, Bot] | None:
        """The chat and the bot, if it can still be woken there."""
        chat = await self.conversations.get(ctx, conversation_id)
        bot = await self.bots.get(ctx, bot_id)
        if (
            chat is None
            or chat.archived_at is not None
            or bot is None
            or bot.status != "active"
            or bot.id not in chat.bot_ids
        ):
            return None
        return chat, bot

    async def _together(self, ctx: TenantContext, team: Team) -> bool:
        """Wake the lead of a team once, when nobody is at work any more (0022 §3)."""
        chat_id, now = team.root.conversation_id, self.clock.now()
        assert chat_id is not None
        held = {t.id for t in team.held_up(now)}
        if any(t.id not in held for t in team.active):
            return False
        for owed in team.owed():
            asker = UUID(str(owed.created_by["id"]))
            if await self._listening(ctx, chat_id, asker) is not None:
                return False  # Its own job wakes that member first.
        back, late = team.back(), team.newly_late(now)
        found = await self._listening(ctx, chat_id, team.lead)
        if not (back or late) or found is None:
            return False
        first, key = (back[0], REPLY_ID) if back else (late[0], LATE_ID)
        wake = UUID(str(first.created_by[key]))
        if await self.tasks.get(ctx, wake) is not None:
            return False
        await self._wake(ctx, team, found, wake, back, late)
        return True

    async def _wake(
        self,
        ctx: TenantContext,
        team: Team,
        to: tuple[Conversation, Bot],
        key: UUID,
        back: tuple[Task, ...],
        late: tuple[Task, ...],
    ) -> None:
        chat, lead = to
        names: dict[UUID, str] = {b.id: b.name for b in await _members(self.bots, ctx, chat)}
        lines = [f"大家都交回了。用户的要求：{team.root.title}"]
        if late:
            lines = [f"能交回的都交回了，还有人卡住。用户的要求：{team.root.title}"]
        documents: list[tuple[UUID, str, str]] = []
        trust: TrustLevel = "untrusted" if team.root.untrusted_handoff else "internal"
        for part in back:
            name = names.get(part.bot_id, "对方")
            newest = team.result_of(part)
            text, how = await self._result(ctx, newest)
            result, attached = _pack(
                text[:MAX_DOCUMENT_CHARS], f"{name} 的结果"[:200], (), self.ids
            )
            documents += attached
            trust = "untrusted" if how == "untrusted" else trust
            outcome = {"done": "已完成", "cancelled": "被用户停止"}.get(newest.status, "没有完成")
            lines += ["", f"## {name}：{part.title}（{outcome}）", result]
        for part in late:
            stuck = next(t for t in team.held_up(self.clock.now()) if team.part_of(t) == part)
            why = "设备离线" if stuck.waiting_on == "device" else "额度用完"
            lines += [
                "",
                f"## {names.get(part.bot_id, '对方')}：{part.title}（{why}，还没做完）",
                "恢复后会接着做，做完再告诉你。",
            ]
        lines += ["", "核对、合并，给用户一份完整结果。"]
        if late:
            lines[-1] = "先决定：换人做、自己补上，还是说明缺什么。然后给用户目前能给的结果。"
        parent = (back or late)[0]
        draft = TaskDraft(
            key,
            lead.id,
            f"汇总：{team.root.title}"[:200],
            {
                "kind": "bot",
                "id": str(parent.bot_id),
                "source": HANDOFF_REPLY_SOURCE,
                "trust": trust,
                "root": str(team.root.id),
                "from_task": str(parent.id),
                CONTINUES: str(team.leading[-1].id),
                TEAM: [str(member) for member in team_members(team.root)],
                RESULTS: [str(part.id) for part in back],
                LATE: [str(part.id) for part in late],
            },
            "\n".join(lines),
            scope_id=team.root.scope_id,
            conversation_id=chat.id,
            parent_id=parent.id,
        )
        async with self.transaction(ctx) as work:
            await self.tasks.create(ctx, draft, self.clock.now(), work=work)
            await _attach(self.documents, ctx, key, documents, trust, self.clock, work)

    async def _one(self, ctx: TenantContext, task: Task) -> bool:
        """Bring one result back to whoever asked for it."""
        if (
            task.created_by.get("source") != HANDOFF_SOURCE
            or task.status not in ("done", "failed")
            or task.background  # The task that goes on with it reports back.
            or task.conversation_id is None
        ):
            return False
        try:
            reply = UUID(str(task.created_by.get(REPLY_ID)))
            sender = UUID(str(task.created_by.get("id")))
        except ValueError:
            return False
        if await self.tasks.get(ctx, reply) is not None:
            return False
        found = await self._listening(ctx, task.conversation_id, sender)
        if found is None:
            return False
        chat, bot = found
        worker = await self.bots.get(ctx, task.bot_id)
        text, trust = await self._result(ctx, task)
        name = worker.name if worker is not None else "对方"
        origin = None if task.parent_id is None else await self.tasks.get(ctx, task.parent_id)
        topic = None if origin is None else await latest_of_topic(self.tasks, ctx, origin)
        result, attached = _pack(text[:MAX_DOCUMENT_CHARS], f"{name} 的结果"[:200], (), self.ids)
        outcome = "已完成" if task.status == "done" else "没有完成"
        lines = [f"你交给 {name} 的工作{outcome}。"]
        if origin:
            lines.append(f"你当时在做：{origin.title}")
        lines += [
            f"你的要求：{task.title}",
            "",
            "对方的结果：",
            result,
            "",
            "接着推进，或向用户总结。",
        ]
        draft = TaskDraft(
            reply,
            bot.id,
            f"{name} 交回：{task.title}"[:200],
            {
                "kind": "bot",
                "id": str(task.bot_id),
                "source": HANDOFF_REPLY_SOURCE,
                "trust": trust,
                "root": str(task.created_by.get("root") or task.id),
                "from_task": str(task.id),
                CONTINUES: None if topic is None else str(topic.id),
                **({TEAM: task.created_by[TEAM]} if TEAM in task.created_by else {}),
            },
            "\n".join(lines),
            scope_id=task.scope_id,
            conversation_id=chat.id,
            parent_id=task.id,
        )
        try:
            async with self.transaction(ctx) as work:
                await self.tasks.create(ctx, draft, self.clock.now(), work=work)
                await _attach(self.documents, ctx, reply, attached, trust, self.clock, work)
        except TaskNotFound:
            return False
        return True

    async def _result(self, ctx: TenantContext, task: Task) -> tuple[str, TrustLevel]:
        assert task.conversation_id is not None
        page = await self.conversations.messages(
            ctx, task.conversation_id, limit=20, task_id=task.id
        )
        said = [
            m
            for m in page
            if m.author_kind == "bot"
            and m.status == "complete"
            and m.text
            and all(block.get("type") != "choice" for block in m.content)
        ]
        # A run that read outside text may repeat it, whatever its message was labelled.
        tainted = task.untrusted_handoff or any(
            run.tainted_by for run in await self.tasks.runs(ctx, task.id)
        )
        if not said:
            return "（没有留下文字结果）", "untrusted" if tainted else "internal"
        text = said[-1].text
        if tainted or said[-1].trust_for(ctx.user_id) == "untrusted":
            return text, "untrusted"
        return text, "internal"
