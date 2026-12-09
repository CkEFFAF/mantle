"""The supervisor: route user messages to tasks and run bots in the background (m22 §4).

Routing order (m22 §4.2):

1. A message that names a task (``task_id``, or a reply to a message of a task) goes there:
   it answers a task waiting on the user, or steers a running one.
2. With no active task for the bot, the message starts a new task.
3. Otherwise a classifier (profile ``classify``) decides between a new task and steering an
   active one. A failure, a timeout (2 s) or confidence under 0.75 asks the user instead:
   the bot posts a choice with each active task and "new task".
"""

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_protocol import Bot, BotStore
from mantle.substrate.conversations_protocol import (
    Conversation,
    ConversationStore,
    Message,
    MessageDraft,
    validate_content,
)
from mantle.substrate.tasks_protocol import (
    Run,
    Task,
    TaskDraft,
    TaskFilter,
    TaskStore,
    Transition,
)

from .agent import AgentRuntime, RunEvent, RunHandle
from .model import Message as ModelMessage
from .model import ModelCall, ModelCaller
from .tasks import TaskService

CONFIDENT = 0.75
CLASSIFY_TIMEOUT_S = 2.0
NEW = "new"
_MENTION = re.compile(r"@([a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?)")
type Decision = Literal["new_task", "steer", "answer", "ask", "chat_only"]
type Instructions = Callable[[Bot], Awaitable[str]]


@dataclass(frozen=True, slots=True)
class RouteDecision:
    decision: Decision
    bot_id: UUID | None = None
    task_id: UUID | None = None
    candidates: tuple[UUID, ...] = ()


def conversation_history(
    store: ConversationStore, limit: int = 20
) -> Callable[[TenantContext, Task], Awaitable[list[ModelMessage]]]:
    """The last messages of the task's conversation as model turns."""

    async def history(ctx: TenantContext, task: Task) -> list[ModelMessage]:
        if task.conversation_id is None:
            return []
        page = await store.messages(ctx, task.conversation_id, limit=limit)
        return [
            ModelMessage("user" if m.author_kind == "user" else "assistant", m.text)
            for m in page
            if m.status == "complete" and m.text and m.author_kind != "system"
        ]

    return history


def _active(task: Task) -> bool:
    return task.status in ("queued", "running", "waiting", "paused")


async def _no_instructions(bot: Bot) -> str:
    return ""


class Supervisor:
    def __init__(
        self,
        *,
        clock: Clock,
        ids: IdSource,
        tasks: TaskStore,
        service: TaskService,
        bots: BotStore,
        conversations: ConversationStore,
        runtime: AgentRuntime,
        model: ModelCaller,
        instructions: Instructions = _no_instructions,
        execute: bool = True,
    ) -> None:
        self._clock = clock
        self._ids = ids
        self._tasks = tasks
        self._service = service
        self._bots = bots
        self._conversations = conversations
        self._runtime = runtime
        self._model = model
        self._instructions = instructions
        self._execute = execute
        self._running: dict[UUID, asyncio.Task[None]] = {}
        service.on_started = self.dispatch

    # Running bots ---------------------------------------------------------------------

    async def dispatch(self, ctx: TenantContext, run: Run) -> None:
        """Run a started run in the background of this process."""
        if not self._execute or run.id in self._running:
            return
        self._running[run.id] = asyncio.create_task(self._drive(ctx, run.task_id, run.id))

    async def wait_idle(self) -> None:
        """Wait for every background run (tests and shutdown)."""
        while self._running:
            await asyncio.gather(*list(self._running.values()), return_exceptions=True)

    async def shutdown(self) -> None:
        for run_id, job in list(self._running.items()):
            self._runtime.cancel(run_id)
            job.cancel()
        await asyncio.gather(*list(self._running.values()), return_exceptions=True)
        self._running.clear()

    async def _drive(self, ctx: TenantContext, task_id: UUID, run_id: UUID) -> None:
        try:
            task = await self._tasks.get(ctx, task_id)
            run = await self._tasks.get_run(ctx, run_id)
            if task is None or run is None:
                return
            bot = await self._bots.get(ctx, task.bot_id)
            if bot is None:
                await self._service.move(
                    ctx, task.id, Transition("failed", error_code="bot_missing")
                )
                return
            handle = RunHandle(ctx, bot, task, run, await self._instructions(bot))
            async for event in self._runtime.execute(handle):
                await self._publish(ctx, bot, task, run, event)
        finally:
            self._running.pop(run_id, None)

    async def _publish(
        self, ctx: TenantContext, bot: Bot, task: Task, run: Run, event: RunEvent
    ) -> None:
        """Write what the user should see into the task's conversation."""
        if task.conversation_id is None:
            return
        blocks: list[dict[str, object]] = []
        if event.kind == "message" and event.text.strip():
            blocks = [{"type": "text", "text": event.text}]
        elif event.kind == "question":
            blocks = [{"type": "notice", "level": "info", "text": event.text or "Waiting"}]
        elif event.kind == "error":
            blocks = [{"type": "notice", "level": "error", "text": event.text or "Failed"}]
        if not blocks:
            return
        content, text = validate_content(blocks)
        await self._conversations.post(
            ctx,
            MessageDraft(
                self._ids(),
                task.conversation_id,
                "bot",
                bot.id,
                "assistant",
                content,
                text,
                task_id=task.id,
                run_id=run.id,
            ),
            self._clock.now(),
        )

    # Routing ---------------------------------------------------------------------------

    async def _bot_for(
        self, ctx: TenantContext, conversation: Conversation, text: str
    ) -> Bot | None:
        bots = [b for b in [await self._bots.get(ctx, i) for i in conversation.bot_ids] if b]
        mentioned = set(_MENTION.findall(text))
        for bot in bots:
            if bot.slug in mentioned:
                return bot
        return bots[0] if bots else None

    async def _task_of(self, ctx: TenantContext, message: Message) -> Task | None:
        task_id = message.task_id
        if task_id is None and message.reply_to is not None:
            parent = await self._conversations.get_message(ctx, message.reply_to)
            task_id = None if parent is None else parent.task_id
        return None if task_id is None else await self._tasks.get(ctx, task_id)

    async def _classify(
        self, ctx: TenantContext, bot: Bot, message: Message, active: list[Task]
    ) -> RouteDecision | None:
        listing = "\n".join(
            f"{task.id}: {task.title} ({task.status}; {task.progress.get('stage', '')})"
            for task in active
        )
        prompt = (
            "Decide whether the user's message starts a new task or adds to one of these "
            "tasks. Answer with JSON: "
            '{"decision": "new_task" or "steer", "task_id": id or null, "confidence": 0..1}.\n'
            f"Tasks:\n{listing}"
        )
        call = ModelCall(
            profile="classify",
            messages=(ModelMessage("system", prompt), ModelMessage("user", message.text)),
            bot_profiles=bot.model_profiles,
            bot_id=bot.id,
            max_output_tokens=200,
        )

        async def ask_model() -> str:
            reply = ""
            async for piece in self._model.stream(ctx, call):
                if piece.kind == "done" and piece.reply is not None:
                    reply = piece.reply.content
            return reply

        try:
            raw = await asyncio.wait_for(ask_model(), CLASSIFY_TIMEOUT_S)
            answer = json.loads(raw)
            confidence = float(answer["confidence"])
            decision = answer["decision"]
        except Exception:  # noqa: BLE001 - any failure means asking the user.
            return None
        if confidence < CONFIDENT:
            return None
        if decision == "new_task":
            return RouteDecision("new_task", bot.id)
        ids = {str(task.id): task.id for task in active}
        if decision == "steer" and str(answer.get("task_id")) in ids:
            return RouteDecision("steer", bot.id, ids[str(answer["task_id"])])
        return None

    async def route(
        self, ctx: TenantContext, conversation: Conversation, message: Message
    ) -> RouteDecision:
        bot = await self._bot_for(ctx, conversation, message.text)
        if bot is None:
            return RouteDecision("chat_only")
        named = await self._task_of(ctx, message)
        if named is not None and _active(named):
            if named.status == "waiting" and named.waiting_on == "user":
                return RouteDecision("answer", named.bot_id, named.id)
            return RouteDecision("steer", named.bot_id, named.id)
        active = [
            task
            for task in await self._tasks.list_tasks(ctx, TaskFilter(bot_id=bot.id), limit=50)
            if _active(task) and task.conversation_id == conversation.id
        ]
        if not active:
            return RouteDecision("new_task", bot.id)
        decided = await self._classify(ctx, bot, message, active)
        if decided is not None:
            return decided
        return RouteDecision("ask", bot.id, candidates=tuple(task.id for task in active[:7]))

    async def handle(
        self, ctx: TenantContext, conversation: Conversation, message: Message
    ) -> RouteDecision:
        """Route a user's message and act on the decision."""
        decision = await self.route(ctx, conversation, message)
        await self.apply(ctx, conversation, message, decision)
        return decision

    async def apply(
        self,
        ctx: TenantContext,
        conversation: Conversation,
        message: Message,
        decision: RouteDecision,
    ) -> None:
        if decision.decision == "new_task" and decision.bot_id is not None:
            title = message.text.strip().split("\n", 1)[0][:200] or "New task"
            await self._service.create(
                ctx,
                TaskDraft(
                    self._ids(),
                    decision.bot_id,
                    title,
                    {"kind": "user", "id": str(ctx.user_id), "message_id": str(message.id)},
                    message.text[:20000],
                    scope_id=conversation.scope_id if conversation.kind == "project" else None,
                    conversation_id=conversation.id,
                ),
            )
        elif decision.decision == "steer" and decision.task_id is not None:
            runs = await self._tasks.runs(ctx, decision.task_id)
            active = [run for run in runs if run.status in ("running", "waiting")]
            if active:
                await self._service.steer(ctx, active[-1].id, message.id)
        elif decision.decision == "answer" and decision.task_id is not None:
            await self._answer(ctx, decision.task_id)
        elif decision.decision == "ask" and decision.bot_id is not None:
            await self._ask(ctx, conversation, message, decision)

    async def _answer(self, ctx: TenantContext, task_id: UUID) -> None:
        """The user answered a waiting task: run it again from the conversation."""
        task = await self._service.move(ctx, task_id, Transition("running"))
        runs = [run for run in await self._tasks.runs(ctx, task.id) if run.status == "running"]
        if runs:
            await self.dispatch(ctx, runs[-1])

    async def _ask(
        self,
        ctx: TenantContext,
        conversation: Conversation,
        message: Message,
        decision: RouteDecision,
    ) -> None:
        options = []
        for task_id in decision.candidates:
            task = await self._tasks.get(ctx, task_id)
            if task is not None:
                options.append({"id": f"t{task_id.hex[:24]}", "label": task.title[:200]})
        options.append({"id": NEW, "label": "Start a new task"})
        content, text = validate_content(
            [
                {
                    "type": "choice",
                    "question_id": str(message.id),
                    "prompt": "Is this about one of my tasks, or something new?",
                    "options": options,
                }
            ]
        )
        await self._conversations.post(
            ctx,
            MessageDraft(
                self._ids(),
                conversation.id,
                "bot",
                decision.bot_id,
                "assistant",
                content,
                text,
                reply_to=message.id,
                provenance={"routing": "ask"},
            ),
            self._clock.now(),
        )

    async def choose(
        self, ctx: TenantContext, choice: Message, option_id: str
    ) -> RouteDecision | None:
        """Act on the user's answer to a routing question; ``None`` if it was not one."""
        if choice.reply_to is None or choice.provenance.get("routing") != "ask":
            return None
        blocks = [b for b in choice.content if b.get("type") == "choice"]
        if not blocks or blocks[0].get("answered"):
            return None
        options = blocks[0].get("options")
        labels = (
            [o.get("id") for o in options if isinstance(o, dict)]
            if isinstance(options, list)
            else []
        )
        if option_id not in labels:
            return None
        original = await self._conversations.get_message(ctx, choice.reply_to)
        conversation = (
            None
            if original is None
            else await self._conversations.get(ctx, original.conversation_id)
        )
        if original is None or conversation is None or choice.author_id is None:
            return None
        if not await self._conversations.mark_answered(ctx, choice.id, option_id):
            return None
        if option_id == NEW:
            decision = RouteDecision("new_task", choice.author_id)
        else:
            candidates = [
                task
                for task in await self._tasks.list_tasks(
                    ctx, TaskFilter(bot_id=choice.author_id), limit=50
                )
                if f"t{task.id.hex[:24]}" == option_id and _active(task)
            ]
            if not candidates:
                return None
            task = candidates[0]
            waiting = task.status == "waiting" and task.waiting_on == "user"
            decision = RouteDecision("answer" if waiting else "steer", task.bot_id, task.id)
        await self.apply(ctx, conversation, original, decision)
        return decision
