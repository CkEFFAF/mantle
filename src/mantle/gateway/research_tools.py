"""Wire scoped runtime tools to the archive and the candidate inbox, never the executor."""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from uuid import UUID

from pydantic import ValidationError

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.redaction import redact_text
from mantle.core.tenancy import TenantContext
from mantle.files.documents import document_text
from mantle.research.board_query import Query
from mantle.research.boards import Definition, Spec
from mantle.research.citations import Citations, NoSource, NotQuoted
from mantle.research.planning import PLANNED, describe, said
from mantle.research.queue import Queues
from mantle.research.records import card_lines
from mantle.research.reminders import Reminders
from mantle.research.runs import Runs
from mantle.research.same_baseline import same_baseline
from mantle.research.story import Story
from mantle.runtime.device_notes import find_device
from mantle.runtime.protocol import DeviceBridge
from mantle.runtime.research_policy import (
    DIRECT,
    PLAN,
    QUEUE,
    RESEARCH_WRITES,
    REVIEWED,
    WEEKLY,
    WEEKLY_WRITE,
    offered_research_tools,
)
from mantle.runtime.research_tools import build_research_tools
from mantle.runtime.tools import Handler, Tool, ToolContext, ToolError, ToolResult
from mantle.substrate.bots_protocol import BotStore
from mantle.substrate.database import Database, DatabaseUnitOfWork
from mantle.substrate.device_access_protocol import InvalidPath, normal_path
from mantle.substrate.duties_protocol import DutyNotFound
from mantle.substrate.events_protocol import EventLog
from mantle.substrate.library import PostgresLibraryStore
from mantle.substrate.library_protocol import LibraryError
from mantle.substrate.papers_protocol import arxiv_id
from mantle.substrate.reminders import PostgresReminderStore
from mantle.substrate.reminders_protocol import REMIND
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_audit import research_actor
from mantle.substrate.research_automation import PostgresAutomationStore
from mantle.substrate.research_automation_protocol import (
    AUTOMATION_SOURCE,
    OWNER_DECIDES,
    RECORD_FIELDS,
    adoptable,
)
from mantle.substrate.research_boards_protocol import Board, InvalidBoard
from mantle.substrate.research_candidates import PostgresCandidateStore, require_research_run
from mantle.substrate.research_candidates_protocol import (
    Candidate,
    CandidateNotFound,
    InvalidCandidate,
)
from mantle.substrate.research_citations import PostgresCitationStore
from mantle.substrate.research_citations_protocol import Citation
from mantle.substrate.research_code import PostgresCodeCardStore
from mantle.substrate.research_code_protocol import CodeCardNotFound
from mantle.substrate.research_events import PostgresEventStore
from mantle.substrate.research_lookup import PostgresResearchLookup
from mantle.substrate.research_lookup_protocol import ResearchEntry
from mantle.substrate.research_proposals import validate_proposal
from mantle.substrate.research_protocol import STILL_RUNNING, InvalidResearch, ResearchNotFound
from mantle.substrate.research_queue_protocol import InvalidQueue, QueueChanged, QueueNotFound
from mantle.substrate.research_records import PostgresExpRecordStore
from mantle.substrate.research_weekly_protocol import InvalidWeekly, WeeklyNotFound
from mantle.substrate.tasks_protocol import TaskStore

from .research_automation import Adopt, build_weeklies
from .research_reading import MAX_READ, ResearchReading
from .routes.research_boards import build_boards

_LOG = logging.getLogger("mantle.research.sync")
_FINDINGS = ("research.finding.add", "research.finding.update")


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


def _cited(saved: Citation) -> ToolResult:
    where = f", line {saved.line}" if saved.line else ""
    return ToolResult(
        f"[^s{saved.number}] stands for this quote{where}. Put it right after the statement it "
        "supports; use the same mark again for the same source."
        + (_PAPER if saved.path and _paper_name(saved.path) else "")
    )


_PAPER = (
    " This file looks like the text of an arXiv paper. If paper.search finds that paper, cite "
    "paper:ID instead of this file and leave this mark out: a reader can open the paper."
)


_NO_ENTRY = (
    "This project has nothing with that id. research.ideas lists ideas and research.search finds "
    "the rest; research.read takes a ref such as D-01 or idea/variant."
)
_NAMES_NOTHING = (
    "Not accepted: it names an id or a ref this project does not have, or one the owner has not "
    "accepted yet. Take ids and refs from research.ideas, research.search or research.read."
)


def _name(item: Candidate) -> str:
    """What the bot itself called a suggestion."""
    words = (item.proposal.get(k) for k in ("method", "name", "title", "slug", "statement"))
    return next((w for w in words if isinstance(w, str)), item.tool)


def waiting(items: list[Candidate], bot_id: UUID, tool: str | None = None) -> str:
    """What this bot has handed in and nobody has decided. It has no ref yet, so a bot that looks
    for it finds nothing and would hand it in again."""
    mine = [i for i in items if i.bot_id == bot_id and (tool is None or i.tool == tool)]
    if not mine:
        return ""
    names = "; ".join(redact_text(_name(i)).replace("\n", " ")[:80] for i in mine[:20])
    more = f"; and {len(mine) - 20} more" if len(mine) > 20 else ""
    return (
        f"\n\nYours that wait for the owner's decision ({len(mine)}): {names}{more}. "
        "They have no ref and cannot be read or drawn until accepted. Do not hand them in again; "
        "tell the owner they are waiting."
    )


def _paper_name(path: str) -> bool:
    stem = re.split(r"[\\/]", path)[-1].rpartition(".")[0]
    return arxiv_id(stem) is not None


def project_tools(
    database: Database,
    clock: Clock,
    ids: IdSource,
    events: EventLog,
    bots: BotStore,
    tasks: TaskStore,
    *,
    proposals: bool,
    devices: DeviceBridge,
    read_file: Handler,
    adopt: Adopt | None = None,
    queues: Callable[[], Awaitable[Queues]] | None = None,
) -> list[Tool]:
    """``read_file`` is ``device.read``: quoting a file passes the same grants as reading it. ``adopt``: how a
    suggestion counts at once where the owner chose the high level (0026)."""
    automation = PostgresAutomationStore(database)
    lookup = PostgresResearchLookup(database)
    candidates = PostgresCandidateStore(database, events)
    weeklies = build_weeklies(database, clock, ids)
    library = PostgresLibraryStore(database, clock)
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

    texts = PostgresCitationStore(database)
    citations = Citations(texts, clock, ids)
    boards = build_boards(database, ids, clock)
    reading = ResearchReading(
        boards, texts, PostgresEventStore(database), Story(boards, PostgresExpRecordStore(database))
    )

    runs = Runs(boards.runs, boards.archive.store, clock.now)

    async def settle(ctx: TenantContext) -> None:
        """Runs that ended close their variant before the bot reads its version (m32 §4.1), or
        what it then suggests names a version that is gone when the owner opens the page."""
        try:
            await runs.reconcile(ctx, boards.experiments)
        except Exception:  # noqa: BLE001 - the tool still works without it
            _LOG.warning("Research run reconciliation failed")

    async def draw(ctx: TenantContext, scope: str, args: JsonObject) -> None:
        """A board that cannot be drawn is refused now, with the reason, not when it is kept."""
        definition = Definition.model_validate(args["definition"])
        for widget in definition.widgets:
            if widget.type == "query":
                Query.model_validate(widget.model_dump())
        try:
            await boards.refresh(
                ctx,
                Board(ids(), scope, "draft", definition.model_dump(mode="json", exclude_none=True)),
            )
        except LookupError:
            raise ToolError(
                "The board names an idea, variant, run or baseline this project does not have. "
                "A baseline can be drawn once the owner has accepted it."
            ) from None

    async def known_baseline(
        ctx: TenantContext, scope: str, args: JsonObject, pending: list[Candidate]
    ) -> str | None:
        for b in await boards.findings.baselines(ctx, scope):
            row: JsonObject = {
                "eval_set": b.eval_set,
                "metrics": dict(b.metrics),
                "run_id": str(b.run_id) if b.run_id else None,
                "test_eval_id": str(b.test_eval_id) if b.test_eval_id else None,
            }
            if same_baseline(args, row):
                return (
                    f"These numbers are {b.code} already ({redact_text(b.method)[:80]}). Use that."
                )
        for c in pending:
            # The very same call again is answered as before.
            if c.tool == "research.baseline.register" and c.proposal != args:
                if same_baseline(args, c.proposal):
                    return (
                        f"These numbers wait for the owner already ({redact_text(_name(c))[:80]}, "
                        f"candidate {c.id}). Do not hand them in again."
                    )
        return None

    async def queue(ctx: TenantContext, scope: str) -> str:
        assert queues is not None
        service = await queues()
        live = await service.store.items(ctx, scope)
        queued = [i for i in live if i.state == "queued"]
        spares = await service.left(ctx, scope)
        _, why = await service.overview(ctx, await service.store.queue(ctx, scope), queued)
        refs = dict[UUID, str]()
        for key in {i.variant_id for i in live}:
            variant = await archive.get_variant(ctx, key)
            refs[key] = f"{(await archive.get_idea(ctx, variant.idea_id)).slug}/{variant.slug}"
        names = {d.id: d.name for d in await devices.devices(ctx)}
        return describe(spares, live, why, refs, names)

    async def plan(ctx: TenantContext, scope: str, args: JsonObject) -> str:
        """Takes effect at once: it can be planned again as long as the run waits."""
        assert queues is not None
        service, item_id = await queues(), UUID(str(args["item_id"]))
        try:
            if (await service.store.get_item(ctx, item_id)).scope_id != scope:
                raise QueueNotFound
            changes: JsonObject = {
                key: args.get(key) for key in PLANNED if key not in ("device_id", "gpus")
            }
            changes |= {k: args[k] for k in ("device_id", "gpus", "reason") if k in args}
            if args.get("anywhere"):
                changes["device_id"] = None
            if "ready_on" in args:
                if not args.get("workdir"):
                    raise ToolError("ready_on needs workdir, the folder on that device.")
                changes["workdirs"] = {str(UUID(str(args["ready_on"]))): args["workdir"]}
            item = await service.edit(ctx, item_id, changes)
        except QueueNotFound:
            raise ToolError("No waiting run of this project has that item_id.") from None
        except QueueChanged:
            raise ToolError("It does not wait any more; read research.queue again.") from None
        except InvalidQueue as error:
            raise ToolError(f"Not accepted: {error} does not go with this mode.") from None
        _, why = await service.overview(ctx, await service.store.queue(ctx, scope), [item])
        now = why.get(item.id, "")
        return f"Planned: {said(item.resources)}. By itself it would be: {now}."

    async def weekly(call: ToolContext, scope: str, name: str, args: JsonObject) -> str:
        ctx = call.tenant
        try:
            if name == WEEKLY_WRITE:
                part, content = str(args["part"]), args["content"]
                assert isinstance(content, dict)
                await weeklies.write(ctx, scope, part, content, call.bot.id)
                return f"Written: {part}. The owner sees it in the report now."
            issue = await weeklies.current(ctx, scope)
            if "doc" not in args:
                return weeklies.brief(issue)
            key = str(args["doc"])
            documents = issue.data["documents"]
            assert isinstance(documents, list)
            if not any(isinstance(d, dict) and d["id"] == key for d in documents):
                raise ToolError("Take doc from the documents research.weekly lists.")
            async with library.transaction(ctx) as unit:
                row = await unit.document(UUID(key))
            return redact_text(await asyncio.to_thread(document_text, row))[:MAX_READ]
        except WeeklyNotFound:
            raise ToolError("No weekly report has been started in this project.") from None
        except LibraryError:
            raise ToolError("That document cannot be read any more.") from None
        except InvalidWeekly as error:
            raise ToolError(f"没有写入：{error}。") from None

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
        ctx, result, missing = call.tenant, "", ""
        kept: Candidate | None = None
        writes = name in RESEARCH_WRITES and name not in DIRECT
        high = writes and adopt is not None and (await automation.get(ctx)).high
        counts = high and call.work is None and adoptable(name, args)
        if writes and not adoptable(name, args):
            if call.task.created_by.get("source") == AUTOMATION_SOURCE:
                raise ToolError("Not in work that started by itself. " + OWNER_DECIDES)
            if high and name == "research.variant.update" and RECORD_FIELDS & set(args):
                raise ToolError(
                    "Hand in decision and status in a call of their own: they wait for the owner, "
                    "and the rest of the record is written at once."
                )
        try:
            # A direct handler call can never substitute for a permission check.
            if not call.permission_checked and name not in offered_research_tools(
                call.bot, scope, clock.now(), permissions=False
            ):
                raise CandidateNotFound
            if name in (QUEUE, PLAN):
                if queues is None:
                    raise CandidateNotFound
                async with database.unit_of_work(ctx, call.work) as unit:
                    await check_live(call, scope, unit)
                if name == QUEUE:
                    return await queue(ctx, scope)
                with research_actor(clock, "bot", call.bot.id):
                    return await plan(ctx, scope, args)
            if name in (WEEKLY, WEEKLY_WRITE):
                async with database.unit_of_work(ctx, call.work) as unit:
                    await check_live(call, scope, unit)
                return await weekly(call, scope, name, args)
            await settle(ctx)
            if name == "research.board.design":
                await draw(ctx, scope, args)
            elif name == "research.snapshot.create":
                Spec.model_validate(args["spec"])
            elif name == "research.variant.update" and "analysis" in args:
                with suppress(ResearchNotFound):  # An unknown one is named below.
                    variant = await archive.get_variant(ctx, UUID(str(args["variant_id"])))
                    if variant.status == "running":
                        raise ToolError(STILL_RUNNING)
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
                    for field in ("text", *(("body",) if name in _FINDINGS else ())):
                        said = args.get(field) if name in REVIEWED else None
                        if isinstance(said, str) and (
                            problem := await citations.problem(ctx, scope, said, unit)
                        ):
                            raise ToolError(problem)
                    try:
                        await validate_proposal(
                            unit.connection_for(database, ctx), ctx, scope, name, args
                        )
                    except CandidateNotFound:
                        # The run and its project were checked above: what is missing is named here.
                        raise ToolError(_NAMES_NOTHING) from None
                    if name == "research.baseline.register":
                        pending = await candidates.candidates(ctx, scope, "pending")
                        if known := await known_baseline(ctx, scope, args, pending):
                            raise ToolError(known, trust="untrusted")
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
                    kept = saved
                    result = f"Candidate {saved.id} ({saved.status}). No research action executed."
                elif name == "research.read":
                    ref = str(args["ref"])
                    try:
                        result = await reading.read(ctx, scope, ref)
                    except ResearchNotFound:
                        missing = await reading.missing(ctx, scope, ref)
                    if missing or ref.strip().strip("[]") == "boards":
                        pending = await candidates.candidates(ctx, scope, "pending")
                        said = waiting(
                            pending, call.bot.id, None if missing else "research.baseline.register"
                        )
                        result, missing = result + said, missing and missing + said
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
                if missing:
                    raise ToolError(
                        missing, trust="untrusted", references=(f"task:{call.task.id}",)
                    )
                if kept is not None:
                    # Without this one, so that repeating a call answers the same.
                    others = [
                        c
                        for c in await candidates.candidates(ctx, scope, "pending")
                        if c.id != kept.id
                    ]
                    result += waiting(others, call.bot.id, name)
            if kept is not None and counts and adopt is not None and kept.status == "pending":
                refused = await adopt(ctx, kept, call.run.started_at)
                if refused is None:
                    return (
                        "Asked the training to stop. You are woken when it has ended."
                        if name == "research.run.stop"
                        else "Written. Read it again before you change it further: its version moved."
                    )
                result += f"\n\nIt was not written, so it waits for the owner: {refused}"
            return result
        except ValidationError as error:
            first = error.errors(include_input=False, include_url=False)[0]
            where = ".".join(str(part) for part in first["loc"])[:200]
            raise ToolError(f"Not accepted: {where or name}: {first['msg'][:200]}") from None
        except (InvalidBoard, InvalidCandidate) as error:
            # These name the field only.
            raise ToolError(
                f"Not accepted: {error}. "
                + (
                    "It changed since you read it: read it again and start from that."
                    if str(error) in ("version", "revision")
                    else "Check that field against what research.read shows."
                )
            ) from None
        except ResearchNotFound:
            # The same words for an id that never was and one of another project.
            raise ToolError(_NO_ENTRY) from None
        except (
            CandidateNotFound,
            DutyNotFound,
            ValueError,
            TypeError,
            OverflowError,
            RecursionError,
        ):
            raise ToolError("Research tool unavailable.") from None

    async def cite(call: ToolContext, scope: str, args: JsonObject) -> ToolResult:
        ctx, quote = call.tenant, str(args["quote"])
        try:
            if not call.permission_checked:
                raise CandidateNotFound
            async with database.unit_of_work(ctx, call.work) as unit:
                await check_live(call, scope, unit)
                if "ref" in args:
                    saved = await citations.quote_object(
                        ctx, scope, call.bot.id, str(args["ref"]), quote, unit
                    )
                    return _cited(saved)
            named = args.get("device") or call.bot.runtime.get("device_id") or call.bot.home_device
            if named is None:
                raise ToolError("Say which device the file is on.")
            device = await find_device(devices, call, str(named))
            path = normal_path(str(args["path"]))
            found = await read_file(call, {"device": str(device.id), "path": path, "whole": True})
            if found.question is not None or not found.ok:
                return found
            async with database.unit_of_work(ctx, call.work) as unit:
                await check_live(call, scope, unit)
                saved = await citations.quote_file(
                    ctx,
                    scope,
                    call.bot.id,
                    (device.id, device.name),
                    path,
                    found.content,
                    quote,
                    unit,
                )
            return _cited(saved)
        except NoSource:
            raise ToolError(
                "This project has nothing with that ref. Use research.search or paper.search."
            ) from None
        except NotQuoted as error:
            near = f" The closest there is:\n{error.near}" if error.near else ""
            return ToolResult(
                "The source does not contain this quote word for word, so there is no mark. Copy "
                f"the words exactly as they stand, or cite another source.{near}",
                ok=False,
                trust="untrusted" if near else "internal",
                references=(f"task:{call.task.id}",),
            )
        except InvalidPath as error:
            raise ToolError(str(error)) from None
        except (CandidateNotFound, ResearchNotFound, InvalidResearch):
            raise ToolError("Research tool unavailable.") from None

    return build_research_tools(
        dispatch, dispatch if proposals else None, cite if proposals else None
    )
