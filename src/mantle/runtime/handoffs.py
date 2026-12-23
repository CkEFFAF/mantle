"""One bot passes work to another member of the same chat and hears back (0015 §4)."""

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel
from mantle.substrate.bots_protocol import Bot, BotStore
from mantle.substrate.conversations_protocol import Conversation, ConversationStore
from mantle.substrate.tasks_protocol import (
    CONTINUES,
    HANDOFF_REPLY_SOURCE,
    HANDOFF_SOURCE,
    TERMINAL,
    Task,
    TaskDraft,
    TaskFilter,
    TaskNotFound,
    TaskStore,
)

from .followups import latest_of_topic
from .group_chat import find_mentions
from .tools import HANDOFF, Tool, ToolContext, ToolError, ToolResult

MAX_PER_CHAIN = 12
"""Handoffs that may follow from one user message, trigger or reminder."""
_RESULT_CHARS = 4000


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
) -> Tool:
    async def hand_off(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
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
        description = "\n".join(lines)
        if any(
            other.bot_id == target.id
            and other.description == description
            and other.status in ("queued", "running", "waiting", "paused")
            for other in chain
        ):
            return ToolResult(f"{target.name} already has this request.")
        if len(chain) >= MAX_PER_CHAIN:
            raise ToolError(
                "Too many handoffs came from one request. Tell the user where it stands."
            )
        tainted = call.trust == "untrusted" or bool(call.tainted_by)
        report = args.get("report_back", True) is not False
        # Work handed back to the same bot within one request is the same piece of work.
        done = next((o for o in chain if o.bot_id == target.id and o.status in TERMINAL), None)
        try:
            await tasks.create(
                ctx,
                TaskDraft(
                    ids(),
                    target.id,
                    request.split("\n", 1)[0][:200],
                    {
                        "kind": "bot",
                        "id": str(call.bot.id),
                        "source": HANDOFF_SOURCE,
                        "trust": "untrusted" if tainted else "internal",
                        "root": root,
                        "from_task": str(task.id),
                        CONTINUES: None if done is None else str(done.id),
                        **({"reply_task_id": str(ids())} if report else {}),
                    },
                    description,
                    scope_id=task.scope_id,
                    conversation_id=chat.id,
                    parent_id=task.id,
                ),
                clock.now(),
                work=call.work,
            )
        except TaskNotFound:
            raise ToolError("That bot is not available") from None
        return ToolResult(
            f"Handed to {target.name}. "
            + (
                "You will be woken with the result; do not wait or redo it."
                if report
                else "The result will not come back to you."
            )
        )

    return Tool(
        HANDOFF,
        "Pass a piece of work to another bot in this chat. Returns at once. The other bot does "
        "not see your work: include everything it needs, and give ids or file paths rather than "
        "long text. It uses its own permissions.",
        {
            "type": "object",
            "properties": {
                "to": {"type": "string", "minLength": 1, "maxLength": 81},
                "request": {"type": "string", "minLength": 1, "maxLength": 4000},
                "materials": {
                    "type": "array",
                    "maxItems": 10,
                    "items": {"type": "string", "minLength": 1, "maxLength": 300},
                    "description": "Record, run, document or message ids, or file paths",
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


@dataclass(frozen=True, slots=True)
class HandoffReplies:
    """Wakes the bot that handed work over. Runs from a durable job, so it may repeat."""

    tasks: TaskStore
    bots: BotStore
    conversations: ConversationStore
    clock: Clock

    async def deliver(self, ctx: TenantContext, task_id: UUID) -> bool:
        task = await self.tasks.get(ctx, task_id)
        if (
            task is None
            or task.created_by.get("source") != HANDOFF_SOURCE
            or task.status not in ("done", "failed")
            or task.conversation_id is None
        ):
            return False
        try:
            reply = UUID(str(task.created_by.get("reply_task_id")))
            sender = UUID(str(task.created_by.get("id")))
        except ValueError:
            return False
        if await self.tasks.get(ctx, reply) is not None:
            return False
        chat = await self.conversations.get(ctx, task.conversation_id)
        bot = await self.bots.get(ctx, sender)
        worker = await self.bots.get(ctx, task.bot_id)
        if (
            chat is None
            or chat.archived_at is not None
            or bot is None
            or bot.status != "active"
            or bot.id not in chat.bot_ids
        ):
            return False
        result, trust = await self._result(ctx, task)
        name = worker.name if worker is not None else "对方"
        origin = None if task.parent_id is None else await self.tasks.get(ctx, task.parent_id)
        topic = None if origin is None else await latest_of_topic(self.tasks, ctx, origin)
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
            },
            "\n".join(lines),
            scope_id=task.scope_id,
            conversation_id=chat.id,
            parent_id=task.id,
        )
        try:
            await self.tasks.create(ctx, draft, self.clock.now())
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
        if len(text) > _RESULT_CHARS:
            text = text[:_RESULT_CHARS] + "…（已截断，全文在会话中）"
        if tainted or said[-1].trust_for(ctx.user_id) == "untrusted":
            return text, "untrusted"
        return text, "internal"
