"""Compose the supervisor, the agent runtime and the task service for this process."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from functools import partial
from typing import cast
from uuid import UUID

from fastapi import FastAPI, Request
from pydantic import JsonValue

from mantle.auth.principal import background_principal
from mantle.context.protocol import CompileRequest, ContextBudgetExceeded, KnowledgeBoundary
from mantle.context.scoring import referenced_pieces
from mantle.context.service import (
    ContextCompiler,
    TokenEstimator,
    most_output_room,
    output_room,
)
from mantle.convo.rooms import RoomRelay
from mantle.core.protocol import Clock, IdSource
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.core.trust import RefId, TrustLevel, external_sources, external_text
from mantle.fabric.bot_connectors import BotConnectorService
from mantle.fabric.connector_stdio import DeviceConnectors
from mantle.files.objects import LocalBlobs, object_key
from mantle.ops.jobs import Worker
from mantle.research.archive import Archive
from mantle.research.rules import Rules
from mantle.research.runs import Runs
from mantle.runtime.agent import (
    AgentRuntime,
    RunHandle,
    RunPrompt,
    RunPromptUnavailable,
    RunTooLong,
    workspace_profile,
)
from mantle.runtime.agent_questions import AgentQuestions
from mantle.runtime.agent_tools import APPROVAL_WAIT_S, AgentToolCalls
from mantle.runtime.connector_permissions import NativeConnector
from mantle.runtime.core_tools import build_core_tools
from mantle.runtime.daily_tools import build_daily_tools
from mantle.runtime.device_jobs import DeviceJobs
from mantle.runtime.device_notes import opening as device_opening
from mantle.runtime.devices import build_device_tools
from mantle.runtime.experiment_tools import build_experiment_tools
from mantle.runtime.external import ExternalRuntime, RuntimeSelector
from mantle.runtime.followups import lineage, placed
from mantle.runtime.group_chat import chat_background, still_said
from mantle.runtime.handoffs import HandoffReplies, build_handoff_reader, build_handoff_tool
from mantle.runtime.learning_tools import build_learning_tools
from mantle.runtime.memory_defaults import verify_memory
from mantle.runtime.model import Message, ToolDef
from mantle.runtime.paper_tools import build_paper_tools
from mantle.runtime.permissions import PermissionEngine
from mantle.runtime.platform_tools import build_platform_tools
from mantle.runtime.skill_tools import SkillRuntime
from mantle.runtime.supervisor import (
    Supervisor,
    conversation_history,
    followed_history,
    model_message,
)
from mantle.runtime.tasks import TaskService
from mantle.runtime.tool_permissions import ToolPermissions
from mantle.runtime.tools import ToolContext, ToolError, ToolRegistry, ToolResult
from mantle.substrate.actions import device_action
from mantle.substrate.actions_protocol import ActionUnavailable
from mantle.substrate.agents import PostgresAgentStore
from mantle.substrate.background import PostgresBackgroundStore
from mantle.substrate.bot_connectors import PostgresBotConnectorStore
from mantle.substrate.bots import PostgresBotStore, PostgresTemplateStore
from mantle.substrate.bots_protocol import Bot, TemplateNotFound
from mantle.substrate.captures_protocol import Capture
from mantle.substrate.connectors import PostgresConnectorStore
from mantle.substrate.context_protocol import (
    ContextPiece,
    ContextTrace,
    ContextTraceItem,
    RecallSelection,
)
from mantle.substrate.context_source import PostgresContextSource
from mantle.substrate.context_traces import PostgresContextTraceStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import RELAY_MESSAGE
from mantle.substrate.database import CONNECTION_ERRORS, Database, DatabaseUnitOfWork
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.device_access_protocol import APPLY_APPROVAL, EXPIRE_APPROVAL
from mantle.substrate.device_notes import PostgresDeviceNoteStore
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_protocol import StreamEvent
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.groups import PostgresGroupStore
from mantle.substrate.handoff_documents import PostgresHandoffDocumentStore
from mantle.substrate.inbox import PostgresInboxStore
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.jobs_protocol import Job, JobDraft
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.library import PostgresLibraryStore
from mantle.substrate.library_protocol import Blob, Missing
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_grants import PostgresMemoryGrantStore
from mantle.substrate.memory_protocol import Embedding
from mantle.substrate.memory_spaces import PostgresMemorySpaceStore
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.records import PostgresRecordStore
from mantle.substrate.refs import PostgresRefStore
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_code import PostgresCodeCardStore
from mantle.substrate.research_findings import PostgresFindingStore
from mantle.substrate.research_lookup import PostgresResearchLookup
from mantle.substrate.research_queue import PostgresQueueStore
from mantle.substrate.research_records import PostgresExpRecordStore
from mantle.substrate.research_refs import PostgresResearchRefs
from mantle.substrate.research_rules import PostgresRuleStore
from mantle.substrate.research_rules_protocol import BotRead, RuleNotFound
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.rooms import PostgresRoomStore
from mantle.substrate.run_limits import PostgresRunLimitStore
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.skills import PostgresSkillStore
from mantle.substrate.tasks import PostgresSupervisionWork, PostgresTaskStore
from mantle.substrate.tasks_protocol import (
    DEVICE_RECHECK,
    HANDOFF_FINISHED,
    Task,
    TaskFilter,
)
from mantle.substrate.triggers import PostgresTriggerStore
from mantle.substrate.usage import PostgresUsageStore
from mantle.substrate.workflows import PostgresWorkflowStore
from mantle.substrate.workspaces import PostgresWorkspaceStore
from mantle.trust.reader import RAW_TOKENS

from .agent_briefs import AgentBriefs
from .agent_quotas import plan_used_up
from .authentication import identity_database
from .background_work import follow_background
from .comment_jobs import follow_comments
from .connector_calls import ConnectorCalls, usage_budget
from .context_compilation import (
    ContextCompilation,
    bot_instructions,
    tool_token_cost,
)
from .context_recall import ContextRecall, recall_excerpt, render_recall
from .device_facts import device_facts
from .device_work import LinkBridge
from .duty_acp import missing_agent
from .duty_jobs import duty_worker
from .experiment_records import ExperimentRecords
from .learning_context import scoped_explanation
from .model_router import RouterCaller, process_router, query_embedding
from .paper_jobs import follow_papers
from .platform import owner_platform
from .quarantine import allowed_preload, isolate_selected, isolated_reader
from .readiness import DatabaseProvider
from .report_jobs import ReportWake, follow_reports
from .research_automation import build_adopt, build_queues, follow_automation
from .research_context import ResearchSources
from .research_tools import project_tools
from .review_jobs import plan_worker, review_worker
from .routes.daily import build_inbox
from .routes.learning import bot_callables as learning_callables
from .routes.learning_content import content_callables
from .routes.learning_exams import question_writer
from .routes.learning_marks import edit_suggester
from .routes.learning_visuals import visual_writer
from .routes.papers import build_papers
from .shared_memory import proposal_tool
from .shared_memory_read import SharedMemoryReads
from .skills import BUILTINS
from .wake import PrepareWake

HISTORY = 20
ROUTE_MESSAGE = "conversation.route"
POLL_INTERVAL = 0.25
_LOGGER = logging.getLogger(__name__)


async def supervisor(request: Request) -> Supervisor:
    """The app's supervisor; its background runs live as long as the process."""
    return _supervisor(request.app, await identity_database(request))


def context_tool_registry(app: FastAPI, database: Database) -> ToolRegistry:
    _supervisor(app, database)
    registry: ToolRegistry = app.state.supervision_tools
    return registry


async def context_tool_definitions(
    app: FastAPI, database: Database, ctx: TenantContext, bot: Bot
) -> tuple[ToolDef, ...]:
    registry = context_tool_registry(app, database)
    return tuple(tool.definition() for tool in await registry.available_for(ctx, bot))


def _supervisor(app: FastAPI, database: Database) -> Supervisor:
    found: Supervisor | None = getattr(app.state, "supervisor", None)
    if found is not None:
        return found
    clock: Clock = app.state.supervision_clock
    ids: IdSource = app.state.supervision_ids
    events = PostgresEventLog(database, clock)
    skill_store = PostgresSkillStore(database, BUILTINS)
    bot_store = PostgresBotStore(database, events, skills=skill_store)
    tasks = PostgresTaskStore(database, events, close_episodes=app.state.local_background_models)
    conversations = PostgresConversationStore(database, events)
    templates = PostgresTemplateStore(database)
    execute = getattr(app.state, "run_bots", True)
    service = TaskService(
        tasks, clock, ids, user_limit=app.state.task_user_limit, eager_start=not execute
    )
    access = PostgresDeviceAccessStore(database, clock)
    devices = LinkBridge(
        lambda: getattr(app.state, "device_links", None), database, clock, dispatch_ids=ids
    )
    device_notes = PostgresDeviceNoteStore(database)
    router = process_router(app, database)
    records = PostgresRecordStore(database, events)
    refs = PostgresRefStore(database, events)
    memory = PostgresMemoryStore(database, events, embedding_model=app.state.embedding_model)
    memory_settings = PostgresWorkspaceStore(database)
    permissions = (
        ToolPermissions(
            PermissionEngine(bot_store, events, clock),
            access,
            clock,
            ids,
            app.state.approval_seconds,
            records,
            refs,
            memory,
            workspaces=memory_settings,
        )
        if app.state.action_permissions
        else None
    )

    async def embed_query(ctx: TenantContext, text: str) -> Embedding | None:
        return await query_embedding(router, ctx, text)

    context_source = PostgresContextSource(database)
    grants = PostgresMemoryGrantStore(database, clock, ids)
    shared_memory = SharedMemoryReads(
        PostgresMemorySpaceStore(database, clock, ids),
        PostgresGroupStore(database, events),
        PostgresScopeStore(database, events),
        memory_settings,
        clock,
    )
    recall_service = ContextRecall(
        context_source,
        bot_store,
        clock,
        None if app.state.embedding_model is None else embed_query,
        grants=grants,
        shared_memory=shared_memory,
    )
    context_recall = recall_service if app.state.local_background_models else None

    async def record_effect(call: ToolContext, device: UUID, op: str) -> None:
        try:
            await device_action(
                database,
                call.tenant,
                device,
                op,
                call.run.id,
                clock.now(),
                bot=call.bot.id,
                scope=call.task.scope_id or call.bot.scope_id,
            )
        except (*CONNECTION_ERRORS, ActionUnavailable):
            raise ToolError("Action history unavailable. Device operation was not sent.") from None

    data_keys = app.state.secrets.data_key if getattr(app.state, "secrets", None) else None
    learning_suggest, learning_graph, _ = learning_callables(database, clock, ids)
    learning_chapter, learning_write = content_callables(database, clock, ids)
    daily_inbox = build_inbox(database, clock, ids, memory, data_keys)

    async def submit_capture(ctx: TenantContext, draft: Capture) -> tuple[str, UUID | None]:
        done = await daily_inbox.submit(ctx, draft)
        return done.outcome, done.capture.id if done.capture else None

    paper_service = build_papers(database, clock, ids)
    core = build_core_tools(
        memory=memory,
        records=records,
        refs=refs,
        tasks=tasks,
        clock=clock,
        ids=ids,
        embed_query=None if app.state.embedding_model is None else embed_query,
        context_recall=context_recall,
        sensitive_recall=recall_service.legacy_pending,
        workspaces=memory_settings,
    )
    handed = PostgresHandoffDocumentStore(database)
    run_limits = PostgresRunLimitStore(database)
    core += [
        build_handoff_tool(
            tasks=tasks,
            bots=bot_store,
            conversations=conversations,
            ids=ids,
            clock=clock,
            documents=handed,
            transaction=database.unit_of_work,
            run_limits=run_limits,
        ),
        build_handoff_reader(tasks=tasks, documents=handed),
    ]
    if context_recall is None:
        legacy = next(tool for tool in core if tool.name == "memory.recall")

        async def recall(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
            if args.get("scope") is not None or await shared_memory.bind(call) is None:
                return await legacy.handler(call, args)
            result = await recall_service(call, args)
            await verify_memory(memory_settings, call, args, write=False)
            return result

        core = [replace(tool, handler=recall) if tool is legacy else tool for tool in core]

    background_commands = PostgresBackgroundStore(database)
    device_tools = build_device_tools(
        bridge=devices,
        access=access,
        clock=clock,
        ids=ids,
        before_effect=record_effect,
        ledger=PostgresAgentStore(database)
        if getattr(app.state, "agent_inventory", False)
        else None,
        permissions=permissions,
        notes=device_notes,
        background=background_commands,
        recorder=ExperimentRecords(
            Archive(PostgresResearchStore(database, events), ids, clock.now),
            Runs(
                PostgresRunInfoStore(database, events),
                PostgresResearchStore(database, events),
                clock.now,
            ),
            PostgresExperimentStore(database),
            PostgresResearchRefs(database),
            clock,
            ids,
            Rules(
                PostgresRuleStore(database, events),
                PostgresResearchStore(database, events),
                PostgresFindingStore(database, events),
                PostgresExperimentStore(database),
                ids,
                clock.now,
                bot_store,
            ),
            PostgresExpRecordStore(database),
        ),
        facts=partial(device_facts, PostgresDeviceRegistry(database, events)),
    )
    registry = ToolRegistry(
        [
            *(
                [
                    proposal_tool(
                        database,
                        clock,
                        ids,
                        PostgresGroupStore(database, events),
                        memory,
                        bot_store,
                        tasks,
                    )
                ]
                if permissions is not None
                else []
            ),
            *core,
            *device_tools,
            *build_daily_tools(
                submit=submit_capture,
                ids=ids,
                collections=daily_inbox.vault.store if daily_inbox.vault else None,
                planner=daily_inbox.planner,
                captures=daily_inbox.captures,
                zone_of=daily_inbox.zone,
                now=clock.now,
            ),
            *build_learning_tools(
                suggest=learning_suggest,
                graph_text=learning_graph,
                chapter_text=learning_chapter,
                write_section=learning_write,
                write_question=question_writer(database, clock, ids),
                suggest_edit=edit_suggester(database, clock, ids),
                write_visual=visual_writer(database, clock, ids),
                scoped_explain=scoped_explanation(
                    PostgresLearningStore(database, ids, clock),
                    memory_settings,
                    PostgresScopeStore(database, events),
                    conversations,
                    clock,
                ),
            ),
            *build_paper_tools(
                paper_service.store,
                propose=paper_service.propose,
                translate=paper_service.translate,
                untranslated=paper_service.untranslated,
            ),
            *project_tools(
                database,
                clock,
                ids,
                events,
                bot_store,
                tasks,
                proposals=permissions is not None,
                devices=devices,
                read_file=next(t.handler for t in device_tools if t.name == "device.read"),
                adopt=build_adopt(app, database, clock),
                queues=build_queues(app),
            ),
            *build_experiment_tools(
                PostgresExperimentStore(database),
                analysis=getattr(app.state, "experiment_analysis", False),
            ),
            *(
                build_platform_tools(
                    owner_platform(database, events, clock, ids, bot_store, templates)
                )
                if permissions is not None
                else []
            ),
        ],
        workspaces=PostgresWorkspaceStore(database),
    )

    caller = RouterCaller(router)
    reader = isolated_reader(caller, TokenEstimator().count) if permissions else None
    questions = (
        AgentQuestions() if getattr(app.state, "agent_inventory", False) and permissions else None
    )

    async def read_skill_file(ctx: TenantContext, blob: Blob) -> bytes:
        objects = getattr(app.state, "library_objects", None)
        if not isinstance(objects, LocalBlobs) or blob.storage_key != object_key(
            ctx.user_id, blob.sha256
        ):
            raise Missing
        stream = await objects.open(ctx.user_id, blob.sha256, 0, blob.size)
        return b"".join([part async for part in stream])

    skill_runtime = (
        SkillRuntime(
            skill_store,
            bot_store,
            tasks,
            PostgresLibraryStore(database, clock),
            clock,
            read_skill_file,
            reader.read,
        )
        if reader
        else None
    )

    async def connectors_for_run(
        call: ToolContext, device: UUID | None = None
    ) -> tuple[NativeConnector, ...]:
        cipher = getattr(app.state, "credential_cipher", None)
        transport = getattr(app.state, "connector_transport", None)
        if cipher is None or transport is None or permissions is None:
            return ()
        connectors = PostgresConnectorStore(database, events, cipher, ids)
        bindings = BotConnectorService(
            PostgresBotConnectorStore(database, events), bot_store, connectors, memory_settings, ids
        )
        broker = ConnectorCalls(
            bindings,
            connectors,
            tasks,
            transport,
            PermissionEngine(bot_store, events, clock),
            access,
            clock,
            ids,
            usage_budget(call.tenant, PostgresUsageStore(database, events), clock, memory_settings),
            devices=DeviceConnectors(
                getattr(app.state, "device_links", None),
                PostgresDeviceRegistry(database, events),
                ids,
            ),
            approval_seconds=app.state.approval_seconds,
        )
        return await broker.available(call, agent_device=device)

    app.state.agent_tool_calls = AgentToolCalls(
        registry,
        tasks,
        bot_store,
        clock,
        database.unit_of_work,
        conversations,
        permissions,
        reader.read if reader else None,
        access=access,
        questions=questions,
        skills=skill_runtime,
        connectors=connectors_for_run,
        approval_wait_s=APPROVAL_WAIT_S,
    )
    history = conversation_history(conversations, HISTORY)
    followed = followed_history(conversations, tasks, HISTORY)

    async def background(ctx: TenantContext, task: Task, own: bool = False) -> list[Message]:
        """What the chat said outside this task, for prompts the compiler does not build."""
        if task.conversation_id is None:
            return []
        linked = task.created_by.get("message_id")
        line = await lineage(tasks, ctx, task)
        found = await chat_background(
            conversations,
            bot_store,
            ctx,
            conversation_id=task.conversation_id,
            task_id=task.id,
            reader=task.bot_id,
            window_tokens=8192,
            skip=(UUID(linked),) if isinstance(linked, str) else (),
            related={item.id for item in line},
            # An agent session holds only its own topic, so other work of this bot is news to it.
            own=own or placed(task),
        )
        return [
            Message(
                "user",
                item.text,
                trust=item.trust,
                references=(f"message:{item.id}",),
                external_sources=item.external_sources,
            )
            for item in found
        ]

    async def native_history(ctx: TenantContext, task: Task) -> list[Message]:
        own = await history(ctx, task)
        if (
            not own
            and not task.untrusted_handoff
            and task.request_trust(ctx.user_id) != "untrusted"
        ):
            # Without a message of its own the request must still come last, not old turns.
            request = f"{task.title}\n\n{task.description}" if task.description else task.title
            own = [
                Message(
                    "user",
                    request,
                    trust=task.request_trust(ctx.user_id),
                    references=(f"task:{task.id}",),
                )
            ]
        return [*await background(ctx, task, own=True), *await followed(ctx, task), *own]

    async def steering_message(ctx: TenantContext, message_id: UUID) -> Message | None:
        message = await conversations.get_message(ctx, message_id)
        return (
            None if message is None or message.status == "redacted" else model_message(ctx, message)
        )

    async def siblings(ctx: TenantContext, task: Task) -> list[Message]:
        others = await tasks.list_tasks(ctx, TaskFilter(bot_id=task.bot_id), limit=20)
        return [
            Message(
                "assistant",
                f"{other.title} ({other.status}; {other.progress.get('stage', 'no stage')})",
                # Mutable progress and titles do not have a source label.
                trust="untrusted",
                references=(f"task:{other.id}",),
            )
            for other in others
            if other.id != task.id and other.status in ("running", "waiting")
        ]

    async def instructions(bot: Bot) -> str:
        template_id, _, version = bot.role.partition("@")
        try:
            return (await templates.template(template_id, int(version))).instructions
        except (TemplateNotFound, ValueError):
            return ""

    research_rules = PostgresRuleStore(database, events)

    async def record_reads(
        ctx: TenantContext, bot_id: UUID, run_id: UUID, pieces: tuple[ContextPiece, ...]
    ) -> None:
        """m32 §4.14: remember which onboarding revision went into this run's context."""
        docs: dict[UUID, int] = {}
        for piece in pieces:
            kind, _, rest = piece.source.partition(":")
            doc, _, number = rest.partition(":")
            if kind == "research.doc" and number.isdigit():
                docs[UUID(doc)] = int(number)
        if not docs:
            return
        seen = {r.doc_id: r.revision_read for r in await research_rules.reads(ctx, bot_id)}
        for doc_id, read in docs.items():
            if seen.get(doc_id, 0) < read:
                try:
                    await research_rules.mark_read(
                        ctx, BotRead(bot_id, doc_id, read, clock.now(), run_id)
                    )
                except RuleNotFound:
                    continue

    compilation = ContextCompilation(
        source=context_source,
        conversations=conversations,
        memory=memory,
        refs=refs,
        records=records,
        scopes=PostgresScopeStore(database, events),
        workspaces=memory_settings,
        learning=PostgresLearningStore(database),
        grants=grants,
        clock=clock,
        research=ResearchSources(
            research_rules,
            PostgresResearchLookup(database),
            PostgresQueueStore(database),
            PostgresResearchStore(database),
            PostgresCodeCardStore(database),
        ),
        bots=bot_store,
    )
    traces = PostgresContextTraceStore(database)

    async def prepare_prompt(
        handle: RunHandle, query: str, tools: tuple[ToolDef, ...]
    ) -> RunPrompt:
        ctx, bot, task = handle.tenant, handle.bot, handle.task
        conversation = None
        boundary = KnowledgeBoundary(ctx.user_id, bot.scope_id, tuple(bot.projects))
        if task.conversation_id is not None:
            conversation = await conversations.get(ctx, task.conversation_id)
            if conversation is None or not boundary.proximity(conversation.scope_id):
                raise RunPromptUnavailable
        source: RefId = f"task:{task.id}"
        trust: TrustLevel = task.request_trust(ctx.user_id)
        message_id: UUID | None = None
        # Without a message, what the chat remembers is read as it was when the run began.
        before_at = handle.run.started_at
        linked = task.created_by.get("message_id")
        current_message = None
        if conversation is not None:
            assigned = await conversations.messages(ctx, conversation.id, limit=32, task_id=task.id)
            current_message = next(
                (
                    item
                    for item in reversed(assigned)
                    if item.author_kind == "user" and item.status == "complete" and item.text
                ),
                None,
            )
        if current_message is None and isinstance(linked, str):
            try:
                linked_id = UUID(linked)
            except ValueError:
                raise RunPromptUnavailable from None
            current_message = await conversations.get_message(ctx, linked_id)
            if (
                current_message is None
                or current_message.status != "complete"
                or current_message.conversation_id != task.conversation_id
            ):
                raise RunPromptUnavailable
        if current_message is not None:
            message_id = current_message.id
            query, trust, source = (
                current_message.text,
                current_message.trust_for(ctx.user_id),
                f"message:{current_message.id}",
            )
            before_at = current_message.created_at
        routing_profile = await workspace_profile(
            ctx,
            bot,
            conversation.scope_id if conversation else task.scope_id,
            PostgresWorkspaceStore(database),
        )
        windows, bytes_per_token = await router.context_budget(
            ctx, bot.model_profiles, tools=bool(tools), profile=routing_profile
        )
        estimator = TokenEstimator(bytes_per_token)
        compiler = ContextCompiler(estimator)
        tool_tokens = tool_token_cost(estimator, tools)
        if handle.skill_note:
            tool_tokens += estimator.count(handle.skill_note.content)
        embedding = None
        if app.state.embedding_model is not None and query.strip():
            embedding = await embed_query(ctx, query[:2000])
        selected_scope = task.scope_id or ""
        # A routed message is its own task. A request the app composed also has a brief, which the
        # chat message does not repeat; without it the bot would only see the short message.
        brief = ""
        if current_message is not None and task.created_by.get("source") and task.description:
            brief = f"Task details:\n{task.description}"
            limit = windows[-1] // 4
            if (size := estimator.count(brief)) > limit:
                brief = brief[: len(brief) * limit // size] + "\n[shortened]"
        line = await lineage(tasks, ctx, task)

        async def assemble(allowed_bot: Bot) -> CompileRequest:
            if conversation is not None and not KnowledgeBoundary(
                ctx.user_id, allowed_bot.scope_id, tuple(allowed_bot.projects)
            ).proximity(conversation.scope_id):
                raise RunPromptUnavailable
            assembled = await compilation.prepare(
                ctx,
                allowed_bot,
                query=query,
                instructions=bot_instructions(bot, handle.instructions),
                window_tokens=windows[-1],
                output_tokens=output_room(windows[-1]),
                tool_tokens=tool_tokens,
                conversation=conversation,
                scope_id=task.scope_id,
                task_id=task.id,
                line=line,
                run_id=handle.run.id,
                before_message=message_id,
                before_at=before_at,
                task_scope=selected_scope
                if selected_scope.rsplit("/", 1)[-1].startswith("task:")
                else None,
                embedding=embedding,
                query_trust=trust,
                query_source=source,
                include_learning=any(t.name == "learning.explain_from_known" for t in tools),
            )
            assembled = await shared_memory.preload(
                assembled,
                ToolContext(
                    ctx,
                    allowed_bot,
                    task,
                    handle.run,
                    trust=trust,
                    tainted_by=handle.skill_note.references if handle.skill_note else (),
                ),
                context_source,
                embedding,
            )
            assembled = replace(assembled, wake=handle.wake, brief=brief)
            if permissions is None:
                return assembled
            return allowed_preload(assembled, allowed_bot, handle.run.id, clock)

        prepared = await assemble(bot)
        try:
            result, window = compiler.fit(prepared, windows)
            raw: dict[UUID, ContextPiece] = {}
            if reader:
                prepared, raw = await isolate_selected(
                    isolated_reader(caller, estimator.count),
                    ctx,
                    prepared,
                    {item.id for item in result.included},
                    external_sources(current_message.provenance) if current_message else (),
                    handle.long,
                    # The reader's own limit, in bytes as this model counts them.
                    int((RAW_TOKENS - estimator.message_overhead) * estimator.bytes_per_token),
                )
                result, window = compiler.fit(prepared, windows)
        except ContextBudgetExceeded:
            raise RunPromptUnavailable from None
        trace = ContextTrace(
            handle.run.id, result.included, result.prefix_hash, result.tokens, clock.now()
        )
        if not await traces.save(ctx, handle.run, trace):
            raise RunPromptUnavailable
        placed = {item.id for item in result.included}
        await record_reads(
            ctx,
            handle.bot.id,
            handle.run.id,
            tuple(piece for piece in prepared.onboarding if piece.id in placed),
        )
        included = {
            item.id for item in result.included if item.kind not in ("message", "pin", "plugin")
        }
        sources = {
            piece.id: piece
            for piece in (
                *prepared.profile,
                *prepared.pins,
                *prepared.candidates,
                *prepared.earlier,
            )
            if piece.id in included
        }

        async def report(reply: str) -> None:
            used = referenced_pieces(tuple(sources.values()), reply)
            await traces.mark_used(ctx, handle.run, used, clock.now())

        initial = tuple(Message(message.role, message.text) for message in result.messages)
        initially_included = {item.id for item in result.included}
        originals = {
            piece.id: piece
            for piece in (
                *prepared.candidates,
                *prepared.pins,
                *prepared.profile,
                *prepared.earlier,
                *prepared.recent,
            )
            if piece.id in initially_included
        }

        def retained(pieces: tuple[ContextPiece, ...]) -> tuple[ContextPiece, ...]:
            return tuple(
                # A retrieved preference may also be present among profile rows
                # but ineligible for the stable block. Preserve its recall ranks.
                replace(
                    originals[piece.id],
                    text_rank=piece.text_rank,
                    vector_rank=piece.vector_rank,
                    similarity=piece.similarity,
                )
                for piece in pieces
                if piece.id in originals
                and (initial_piece := raw.get(piece.id, originals[piece.id])) is not None
                and (piece.kind, piece.scope_id, piece.text, piece.trust, piece.source)
                == (
                    initial_piece.kind,
                    initial_piece.scope_id,
                    initial_piece.text,
                    initial_piece.trust,
                    initial_piece.source,
                )
            )

        async def refit(
            previous: tuple[Message, ...], suffix: tuple[Message, ...]
        ) -> tuple[Message, ...]:
            nonlocal sources
            if message_id is not None:
                updated = await conversations.get_message(ctx, message_id)
                if updated is None or updated.status != "complete" or updated.text != query:
                    raise RunPromptUnavailable
            current_bot = await bot_store.get(ctx, bot.id)
            if current_bot is None or (reader and current_bot.version != bot.version):
                raise RunPromptUnavailable
            refreshed = replace(await assemble(current_bot), query=prepared.query)
            profile, pins, candidates, earlier, recent = (
                retained(pieces)
                for pieces in (
                    refreshed.profile,
                    refreshed.pins,
                    refreshed.candidates,
                    refreshed.earlier,
                    refreshed.recent,
                )
            )
            present = {piece.id for piece in (*profile, *pins, *candidates, *earlier, *recent)}
            # Something newer may only have ranked above a memory: that takes nothing back.
            outranked = tuple(
                raw.get(piece.id, piece)
                for piece in (*prepared.profile, *prepared.candidates)
                if piece.id in initially_included and piece.id not in present
            )
            if outranked:
                kept = await recall_service.refresh(
                    ctx,
                    refreshed.boundary,
                    RecallSelection(outranked, False, bot_id=bot.id, run_id=handle.run.id),
                )
                still = replace(refreshed, candidates=kept.pieces)
                if permissions is not None:
                    still = allowed_preload(still, current_bot, handle.run.id, clock)
                candidates += tuple(
                    originals[piece.id] for piece in still.candidates if piece.id in originals
                )
            # The same goes for what was said in the chat: others go on talking while this runs.
            said = {piece.id for piece in recent}
            if conversation is not None:
                for piece in prepared.recent:
                    if piece.id not in originals or piece.id in said:
                        continue
                    row = await conversations.get_message(ctx, piece.id)
                    shown = raw.get(piece.id, piece)
                    if still_said(row, conversation.id, shown.text) and (
                        row is not None and row.trust_for(ctx.user_id) == shown.trust
                    ):
                        said.add(piece.id)
                recent = tuple(originals[p.id] for p in prepared.recent if p.id in said)
            available = {
                piece.id: piece for piece in (*profile, *pins, *candidates, *earlier, *recent)
            }
            withdrew = not originals.keys() <= available.keys()
            if withdrew and handle.long is not None:
                handle.long.withdraw(
                    {piece.source for piece in available.values()},
                    [piece.source for piece in originals.values()],
                )
            explicit: dict[UUID, ContextPiece] = {}
            replay = []
            for message in suffix:
                if message.recall is not None and context_recall is not None:
                    live = (
                        await context_recall.refresh(ctx, refreshed.boundary, message.recall)
                        if "memory.recall" in current_bot.tools
                        and message.recall.bot_id == current_bot.id
                        and message.recall.run_id == handle.run.id
                        else replace(message.recall, pieces=())
                    )
                    withdrew |= len(live.pieces) != len(message.recall.pieces)
                    result = render_recall(live)
                    explicit.update(
                        (piece.id, replace(piece, text=recall_excerpt(piece)))
                        for piece in live.pieces
                    )
                    source_ref = (result.references or message.references or (source,))[0]
                    if reader:
                        # The suffix already contains the isolated text. Never
                        # reinsert the raw result on a context re-fit.
                        replay.append(message)
                        continue
                    message = replace(
                        message,
                        content=external_text(result.content, result.trust, source_ref),
                    )
                replay.append(message)
            if withdrew:
                # Messages anywhere in the suffix can repeat evidence that is no longer visible.
                previous = ()
                if reader:
                    # No model output is re-used across a withdrawal, including
                    # summaries that might quote the withdrawn material.
                    explicit.clear()
                replay = [
                    replace(
                        message,
                        content="Earlier tool output was withheld."
                        if message.role == "tool"
                        else "",
                        tool_calls=tuple(
                            replace(call, arguments="{}") for call in message.tool_calls
                        ),
                        reasoning="",
                    )
                    if (reader or message.recall is None) and message.role != "user"
                    else message
                    for message in replay
                ]
            extra = sum(
                estimator.count(message.content)
                + (estimator.count(message.reasoning) if message.reasoning else 0)
                + sum(
                    estimator.count(json.dumps(asdict(call), ensure_ascii=False))
                    for call in message.tool_calls
                )
                for message in (*previous, *replay)
            )
            try:
                adjusted = compiler.compile(
                    replace(
                        refreshed,
                        window_tokens=window,
                        tool_tokens=refreshed.tool_tokens + extra,
                        profile=profile,
                        pins=pins,
                        candidates=candidates,
                        earlier=earlier,
                        recent=recent,
                    )
                )
            except ContextBudgetExceeded:
                raise RunTooLong from None
            messages = tuple(Message(message.role, message.text) for message in adjusted.messages)
            sources = {
                item.id: available[item.id]
                for item in adjusted.included
                if item.kind not in ("message", "pin", "plugin")
            }
            traced = tuple(
                ContextTraceItem(piece.id, piece.kind, "recalled", estimator.count(piece.text))
                for piece in explicit.values()
                if piece.id not in sources
            )
            sources.update(explicit)
            snapshot = ContextTrace(
                handle.run.id,
                (*adjusted.included, *traced),
                adjusted.prefix_hash,
                adjusted.tokens + extra,
                clock.now(),
            )
            if not await traces.save(ctx, handle.run, snapshot):
                raise RunPromptUnavailable
            return (*messages[:-1], *previous, messages[-1], *replay)

        return RunPrompt(
            initial,
            result.tainted_by,
            output_room(window),
            report,
            refit,
            window,
            routing_profile=routing_profile,
            most_output_tokens=most_output_room(window),
        )

    runtime = AgentRuntime(
        connectors=connectors_for_run,
        skills=skill_runtime,
        model=caller,
        permissions=permissions,
        read_external=reader.read if reader else None,
        tasks=tasks,
        service=service,
        registry=registry,
        clock=clock,
        history=native_history,
        steering_message=steering_message,
        siblings=siblings,
        prepare_prompt=prepare_prompt if app.state.local_background_models else None,
        check_recall=recall_service.legacy_visible,
        run_limits=run_limits,
    )

    async def confirm_absence(ctx: TenantContext, device: UUID, agent: str, offline: bool) -> bool:
        links = getattr(app.state, "device_links", None)
        if links is None:
            return False
        features = links.online(ctx.user_id, device)
        if offline:
            return features is None
        if features is None or "agents.v1" not in features:
            return False
        return await missing_agent(links, ctx, device, agent, ids())

    async def used_up(ctx: TenantContext, device: UUID, agent: str, cwd: str) -> bool:
        links = getattr(app.state, "device_links", None)
        return links is not None and await plan_used_up(
            app.state, links, ctx.user_id, device, agent, cwd
        )

    external = ExternalRuntime(
        agent_tools=app.state.agent_tool_calls,
        confirm_absence=confirm_absence,
        used_up=used_up,
        questions=questions,
        resume_mcp=app.state.agent_tool_calls.resume if questions else None,
        ledger=PostgresAgentStore(database)
        if getattr(app.state, "agent_inventory", False)
        else None,
        bridge=devices,
        permissions=permissions,
        access=access,
        tasks=tasks,
        service=service,
        clock=clock,
        ids=ids,
        history=history,
        followed=followed,
        background=background,
        run_limits=run_limits,
        read_external=reader.read if reader else None,
        prepare_briefs=AgentBriefs(
            compilation,
            bot_store,
            conversations,
            traces,
            clock,
            None if app.state.embedding_model is None else embed_query,
            reader,
        ).prepare
        if app.state.local_background_models
        else None,
    )
    found = Supervisor(
        clock=clock,
        ids=ids,
        tasks=tasks,
        service=service,
        bots=bot_store,
        conversations=conversations,
        runtime=RuntimeSelector(runtime, external),
        model=caller,
        instructions=instructions,
        execute=execute,
        opening=partial(device_opening, bridge=devices, notes=device_notes),
        transaction=lambda ctx: database.unit_of_work(ctx, None),
        access=access,
        wake=PrepareWake(
            tasks,
            PostgresUsageStore(database, events),
            PostgresInboxStore(database, events),
            devices.candidates,
            clock,
            conversations,
        )
        if permissions
        else None,
        workflow_input=PostgresWorkflowStore(database, events).input_for if permissions else None,
        trigger_input=PostgresTriggerStore(database, events).input_for if permissions else None,
        device_jobs=DeviceJobs(
            tasks,
            service,
            bot_store,
            devices,
            devices.candidates,
            access,
            permissions,
            clock,
            ids,
            receiving=devices.receiving,
        )
        if permissions
        else None,
    )
    app.state.supervisor = found
    app.state.supervision_tools = registry
    app.state.supervised_service = service
    return found


def tenant_of(user_id: UUID) -> TenantContext:
    return background_principal(user_id).tenant()


def route_job(
    ctx: TenantContext, conversation_id: UUID, message_id: UUID, now: datetime
) -> JobDraft:
    return JobDraft(
        "interactive",
        ROUTE_MESSAGE,
        now,
        f"{ROUTE_MESSAGE}:{message_id}",
        owner_id=ctx.user_id,
        payload={"conversation_id": str(conversation_id), "message_id": str(message_id)},
    )


def _routing_worker(app: FastAPI, database: Database) -> Worker:
    clock: Clock = app.state.supervision_clock
    events = PostgresEventLog(database, clock)
    conversations = PostgresConversationStore(database, events)
    ids: IdSource = app.state.supervision_ids

    async def route_copy(
        ctx: TenantContext, conversation_id: UUID, message_id: UUID, work: UnitOfWork
    ) -> None:
        now = clock.now()
        await PostgresJobQueue(database).enqueue(
            route_job(ctx, conversation_id, message_id, now),
            now,
            work=cast(DatabaseUnitOfWork, work),
        )

    relay = RoomRelay(
        PostgresRoomStore(database, events, tenant_of),
        conversations,
        lambda ctx: database.unit_of_work(ctx, None),
        ids,
        route_copy,
        tenant_of,
    )
    worker = Worker(
        PostgresJobQueue(
            database,
            kinds=(
                ROUTE_MESSAGE,
                RELAY_MESSAGE,
                EXPIRE_APPROVAL,
                APPLY_APPROVAL,
                DEVICE_RECHECK,
                HANDOFF_FINISHED,
            ),
        ),
        clock,
    )

    @worker.job_handler(DEVICE_RECHECK)
    async def recheck_device(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Device waits require a tenant")
        ctx = background_principal(job.owner_id).tenant()
        if not await _supervisor(app, database).resume_device_job(
            ctx, UUID(job.payload["run_id"]), int(job.payload["epoch"])
        ):
            now = clock.now()
            await PostgresJobQueue(database).enqueue(
                JobDraft(
                    "background",
                    DEVICE_RECHECK,
                    now + timedelta(seconds=15),
                    f"device.recheck:job:{job.id}",
                    job.owner_id,
                    job.payload,
                ),
                now,
            )

    @worker.job_handler(EXPIRE_APPROVAL)
    @worker.job_handler(APPLY_APPROVAL)
    async def settle(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Approval jobs require a tenant")
        ctx = background_principal(job.owner_id).tenant()
        await _supervisor(app, database).reconcile_approval(ctx, UUID(job.payload["approval_id"]))
        app.state.supervision_run_wake.set()

    @worker.job_handler(RELAY_MESSAGE)
    async def relay_message(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Relayed messages require a tenant")
        ctx = background_principal(job.owner_id).tenant()
        await relay.relay(ctx, UUID(job.payload["message_id"]), clock.now())

    @worker.job_handler(HANDOFF_FINISHED)
    async def handoff_finished(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Handoff jobs require a tenant")
        ctx = background_principal(job.owner_id).tenant()
        events = PostgresEventLog(database, clock)
        replies = HandoffReplies(
            PostgresTaskStore(database, events),
            PostgresBotStore(database, events),
            conversations,
            clock,
            PostgresHandoffDocumentStore(database),
            ids,
            database.unit_of_work,
        )
        await replies.deliver(ctx, UUID(job.payload["task_id"]))
        app.state.supervision_run_wake.set()

    @worker.job_handler(ROUTE_MESSAGE)
    async def route_message(job: Job) -> None:
        if job.owner_id is None:
            raise ValueError("Routing jobs require a tenant")
        ctx = background_principal(job.owner_id).tenant()
        message_id = UUID(job.payload["message_id"])
        message = await conversations.get_message(ctx, message_id)
        if message is None or message.author_kind != "user" or message.status != "complete":
            return
        conversation = await conversations.get(ctx, message.conversation_id)
        if conversation is None or conversation.archived_at is not None:
            return
        found = _supervisor(app, database)
        decisions = await found.route(ctx, conversation, message)
        async with database.unit_of_work(ctx, None) as work:
            if not await conversations.claim_routing(ctx, message_id, clock.now(), work=work):
                return
            for index, decision in enumerate(decisions):
                await found.apply(
                    ctx, conversation, message, decision, work=work, assign=index == 0
                )
        if not getattr(app.state, "run_bots", True):
            for decision in decisions:
                await found.start_after_route(ctx, decision)
        app.state.supervision_run_wake.set()

    return worker


def on_event(app: FastAPI, stream: StreamEvent) -> None:
    event = stream.event
    if event.type == "research.run.ended":
        app.state.report_wake.receive(stream)
    if event.type in ("task.created", "task.updated", "run.ended"):
        app.state.supervision_run_wake.set()
    if event.type == "run.ended":
        app.state.background_wake.set()
    if event.type == "run.ended" and event.payload.get("status") in ("cancelled", "paused", "lost"):
        found: Supervisor | None = getattr(app.state, "supervisor", None)
        run_id = event.payload.get("run_id")
        if found is not None and isinstance(run_id, str):
            with suppress(ValueError):
                found.stop(UUID(run_id))


@asynccontextmanager
async def run_supervision(app: FastAPI, config: Settings) -> AsyncIterator[None]:
    if "m2" not in config.features or config.database_url is None:
        yield
        return
    provider: DatabaseProvider = app.state.databases
    wake: asyncio.Event = app.state.supervision_wake
    run_wake: asyncio.Event = app.state.supervision_run_wake
    clock: Clock = app.state.supervision_clock

    async def follow_routes() -> None:
        worker: Worker | None = None
        while True:
            wake.clear()
            try:
                database = await provider.get()
                if worker is None and database is not None and await database.schema_ready():
                    worker = _routing_worker(app, database)
                if worker is not None and await worker.run_once():
                    continue
            except* CONNECTION_ERRORS:
                _LOGGER.warning("Routing worker waiting for PostgreSQL")
            with suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), POLL_INTERVAL)

    async def follow_duties(
        build: Callable[[FastAPI, Database], Worker] = duty_worker,
    ) -> None:
        worker: Worker | None = None
        while True:
            try:
                database = await provider.get()
                if worker is None and database is not None and await database.schema_ready():
                    worker = build(app, database)
                if worker is not None and await worker.run_once():
                    continue
            except* CONNECTION_ERRORS:
                _LOGGER.warning("Duty worker waiting for PostgreSQL")
            await asyncio.sleep(POLL_INTERVAL)

    async def follow_runs() -> None:
        work: PostgresSupervisionWork | None = None
        while True:
            run_wake.clear()
            did_work = False
            try:
                if getattr(app.state, "run_bots", True):
                    database = await provider.get()
                    if work is None and database is not None and await database.schema_ready():
                        work = PostgresSupervisionWork(database)
                    if database is not None and work is not None:
                        due = await work.due_runs(clock.now())
                        queued = await work.queued_bots(app.state.task_user_limit)
                        if due or queued:
                            active = _supervisor(app, database)
                            for owner, run_id in due:
                                await active.recover(background_principal(owner).tenant(), run_id)
                            for owner, bot_id in queued:
                                started = await active.start_queued(
                                    background_principal(owner).tenant(), bot_id
                                )
                                did_work |= started
            except CONNECTION_ERRORS:
                _LOGGER.warning("Supervisor waiting for PostgreSQL")
            if not did_work:
                with suppress(TimeoutError):
                    await asyncio.wait_for(run_wake.wait(), POLL_INTERVAL)

    routes = asyncio.create_task(follow_routes(), name="mantle-routing")
    runs = asyncio.create_task(follow_runs(), name="mantle-supervision")
    followers = [routes, runs, asyncio.create_task(follow_reports(app), name="mantle-reports")]
    if getattr(app.state, "run_bots", True):
        followers.append(asyncio.create_task(follow_duties(), name="mantle-duties"))
        followers.append(asyncio.create_task(follow_duties(plan_worker), name="mantle-councils"))
        followers.append(asyncio.create_task(follow_duties(review_worker), name="mantle-reviews"))
    followers.append(asyncio.create_task(follow_background(app), name="mantle-background"))
    followers.append(asyncio.create_task(follow_automation(app), name="mantle-automation"))
    followers.append(
        asyncio.create_task(
            follow_papers(app, lambda db: RouterCaller(process_router(app, db))),
            name="mantle-paper-assistant",
        )
    )
    if "m4" in config.features:
        followers.append(
            asyncio.create_task(
                follow_comments(app, lambda db: RouterCaller(process_router(app, db))),
                name="mantle-comment-suggestions",
            )
        )
    try:
        yield
    finally:
        for follower in followers:
            follower.cancel()
        await asyncio.gather(*followers, return_exceptions=True)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.supervision_clock = clock
    app.state.supervision_ids = ids
    app.state.supervision_wake = asyncio.Event()
    app.state.report_wake = ReportWake()
    app.state.supervision_run_wake = asyncio.Event()
    app.state.background_wake = asyncio.Event()
