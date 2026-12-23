"""Wire scoped runtime tools to the archive and the candidate inbox, never the executor."""

from uuid import UUID

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.research.boards import Definition, Spec
from mantle.research.records import card_lines
from mantle.research.reminders import Reminders
from mantle.runtime.research_policy import RESEARCH_WRITES, offered_research_tools
from mantle.runtime.research_tools import build_research_tools
from mantle.runtime.tools import Tool, ToolContext, ToolError
from mantle.substrate.bots_protocol import BotStore
from mantle.substrate.database import Database, DatabaseUnitOfWork
from mantle.substrate.duties_protocol import DutyNotFound
from mantle.substrate.events_protocol import EventLog
from mantle.substrate.reminders import PostgresReminderStore
from mantle.substrate.reminders_protocol import REMIND
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_audit import research_actor
from mantle.substrate.research_candidates import PostgresCandidateStore, require_research_run
from mantle.substrate.research_candidates_protocol import Candidate, CandidateNotFound
from mantle.substrate.research_code import PostgresCodeCardStore
from mantle.substrate.research_code_protocol import CodeCardNotFound
from mantle.substrate.research_lookup import PostgresResearchLookup
from mantle.substrate.research_lookup_protocol import ResearchEntry
from mantle.substrate.research_proposals import validate_proposal
from mantle.substrate.research_protocol import ResearchNotFound
from mantle.substrate.tasks_protocol import TaskStore


def _inspection(rows: list[ResearchEntry]) -> str:
    # Only the store's redacted, single-line projections reach the model.
    # Code spans keep links, images and formatting in user text inert.
    def literal(value: str) -> str:
        return "`" + value.replace("`", "′") + "`"

    lines: list[str] = []
    for row in rows:
        fields = [row.kind, row.code, str(row.id), row.title, row.status, row.summary, row.rel]
        if row.idea_id is not None:
            fields.append("idea " + str(row.idea_id))
        lines.append("- " + " · ".join(literal(f) for f in fields if f))
    return "\n".join(lines) or "No matching research entries."


def project_tools(
    database: Database,
    clock: Clock,
    ids: IdSource,
    events: EventLog,
    bots: BotStore,
    tasks: TaskStore,
    *,
    proposals: bool,
) -> list[Tool]:
    lookup = PostgresResearchLookup(database)
    candidates = PostgresCandidateStore(database, events)
    reminders = Reminders(PostgresReminderStore(database, events), clock, ids)

    archive = PostgresResearchStore(database)
    cards = PostgresCodeCardStore(database)

    async def _codebase(ctx: TenantContext, scope: str) -> str:
        lines: list[str] = []
        for repo in (await archive.repos(ctx, scope))[:3]:
            try:
                lines += card_lines(repo.name, await cards.get(ctx, repo.id))
            except CodeCardNotFound:
                continue
        return "\n".join(lines).strip() or "No codebase card in this project yet."

    async def check_live(call: ToolContext, scope: str, unit: DatabaseUnitOfWork) -> None:
        ctx = call.tenant
        bot = await bots.get(ctx, call.bot.id, work=unit)
        if (
            bot is None
            or bot.version != call.bot.version
            or bot.runtime != call.bot.runtime
            or bot.tools != call.bot.tools
            or bot.projects != call.bot.projects
            or (
                bot.permission_mode != call.bot.permission_mode
                and bot.permission_mode.get("preset") != "full_trust"
            )
            or not await tasks.check_lease(ctx, call.run, clock.now(), work=unit)
        ):
            raise CandidateNotFound
        task_id = await require_research_run(
            unit.connection_for(database, ctx),
            ctx,
            bot.id,
            bot.version,
            scope,
            call.run.id,
            call.run.lease_epoch,
            clock.now(),
        )
        task = await tasks.get(ctx, task_id, work=unit)
        if task is None or task_id != call.task.id or task.scope_id != call.task.scope_id:
            raise CandidateNotFound

    async def dispatch(call: ToolContext, name: str, scope: str, args: JsonObject) -> str:
        ctx = call.tenant
        try:
            # A direct handler call can never substitute for a permission check.
            if not call.permission_checked and name not in offered_research_tools(
                call.bot, scope, clock.now(), permissions=False
            ):
                raise CandidateNotFound
            if name == "research.board.design":
                Definition.model_validate(args["definition"])
            elif name == "research.snapshot.create":
                Spec.model_validate(args["spec"])
            async with database.unit_of_work(ctx, call.work) as unit:
                await check_live(call, scope, unit)
                if name == REMIND:
                    with research_actor(clock, "bot", call.bot.id):
                        reminder = await reminders.propose(
                            ctx,
                            scope,
                            call.bot.id,
                            call.bot.version,
                            call.run.id,
                            call.run.lease_epoch,
                            args,
                            conversation_id=call.task.conversation_id,
                            work=unit,
                        )
                    result = (
                        f"Reminder {reminder.id} {reminder.status} for "
                        f"{reminder.due_at.isoformat()}. You will be woken in this chat then."
                    )
                elif name in RESEARCH_WRITES:
                    await validate_proposal(
                        unit.connection_for(database, ctx), ctx, scope, name, args
                    )
                    draft = Candidate(
                        ids(), scope, call.bot.id, call.run.id, name, args, clock.now()
                    )
                    with research_actor(clock, "bot", call.bot.id):
                        saved = await candidates.propose(
                            ctx,
                            draft,
                            lease_epoch=call.run.lease_epoch,
                            bot_version=call.bot.version,
                            work=unit,
                        )
                    result = f"Candidate {saved.id} ({saved.status}). No research action executed."
                elif name == "research.codebase":
                    result = await _codebase(ctx, scope)
                else:
                    rows = await lookup.lookup(
                        ctx,
                        scope,
                        name,
                        key=UUID(str(args["id"])) if "id" in args else None,
                        query=str(args["q"]) if "q" in args else None,
                        work=unit,
                    )
                    result = _inspection(rows)
                # The lease may have expired while waiting for locked rows. Roll back the draft.
                if not await tasks.check_lease(ctx, call.run, clock.now(), work=unit):
                    raise CandidateNotFound
                return result
        except (
            CandidateNotFound,
            ResearchNotFound,
            DutyNotFound,
            ValueError,
            TypeError,
            OverflowError,
            RecursionError,
        ):
            raise ToolError("Research tool unavailable.") from None

    return build_research_tools(dispatch, dispatch if proposals else None)
