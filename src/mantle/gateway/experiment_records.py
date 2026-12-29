"""Write the record of an experiment a bot starts: idea, variant, sources, code and run (0023)."""

import posixpath
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

from mantle.core.permissions import ResearchAction
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.research.archive import Archive
from mantle.research.rules import Rules
from mantle.research.runs import Runs
from mantle.runtime.experiment_record import Code, Plan, Recorded, Started
from mantle.runtime.permissions import ActionRequest, evaluate
from mantle.runtime.research_policy import from_own_device, research_project
from mantle.runtime.tools import ToolContext, ToolError
from mantle.substrate.experiments_protocol import (
    ExperimentChanges,
    ExperimentDraft,
    ExperimentStatus,
    ExperimentStore,
)
from mantle.substrate.research_audit import research_actor
from mantle.substrate.research_automation_protocol import (
    AUTOMATION_SOURCE,
    LOOK_AT,
    OWNER_DECIDES,
)
from mantle.substrate.research_protocol import (
    Idea,
    InvalidResearch,
    Repo,
    ResearchConflict,
    ResearchNotFound,
    Variant,
)
from mantle.substrate.research_records_protocol import (
    ExpRecord,
    ExpRecordConflict,
    ExpRecordStore,
    InvalidExpRecord,
)
from mantle.substrate.research_refs_protocol import Ref, RefEntry, ResearchRefs, parse_ref

_NO_SOURCE = "no finding or document it comes from is on record; add one with research.finding.add"
_NO_CODE = "the folder is not a git repository, so the code version is unknown"
_EXPECT = (
    "This variant is compared with another, so say in experiment.expect what should change before "
    "it runs: the metric that decides (role main), what the idea aims at (target) and what must not "
    "get worse (guard), each with dir or a bound and why"
)
_KEPT = "the variant already has an expectation from before its first run; that one is kept"
_ENDS: dict[str, ExperimentStatus] = {"done": "finished", "lost": "crashed"}
_DIRTY = "the code has uncommitted changes, so the commit alone does not reproduce this run"


class ExperimentRecords:
    def __init__(
        self,
        archive: Archive,
        runs: Runs,
        experiments: ExperimentStore,
        refs: ResearchRefs,
        clock: Clock,
        ids: IdSource,
        rules: Rules | None = None,
        records: ExpRecordStore | None = None,
    ) -> None:
        self.rules, self.records = rules, records
        self.archive, self.runs, self.experiments = archive, runs, experiments
        self.refs, self.clock, self.ids = refs, clock, ids

    def project(self, call: ToolContext) -> str | None:
        kind = call.bot.runtime.get("kind")
        return research_project(
            call.bot,
            call.task.scope_id,
            call.tenant.user_id,
            acp=kind != "native" or from_own_device(call.bot, call.trust, call.tainted_by),
        )

    async def _find(
        self, ctx: TenantContext, scope: str, plan: Plan
    ) -> tuple[Idea | None, Variant | None, Variant | None]:
        try:
            idea, _ = await self.archive.resolve(ctx, plan.idea, scope)
        except ResearchNotFound:
            return None, None, await self._start(ctx, scope, plan, None)
        return (
            idea,
            await self.archive.store.find_variant(ctx, idea.id, plan.variant),
            await self._start(ctx, scope, plan, idea),
        )

    async def _start(
        self, ctx: TenantContext, scope: str, plan: Plan, idea: Idea | None
    ) -> Variant | None:
        """What the change was made on: a variant of this idea or, as idea/variant, of another."""
        if plan.parent:
            ref = plan.parent if "/" in plan.parent else f"{plan.idea}/{plan.parent}"
            try:
                return (await self.archive.resolve(ctx, ref, scope))[1]
            except ResearchNotFound:
                return None
        slug = idea.slug if idea else plan.idea
        said = await self.archive.said_start(ctx, scope, slug, plan.change)
        return await self.archive.store.get_variant(ctx, said) if said else None

    async def _sources(self, ctx: TenantContext, scope: str, plan: Plan) -> list[RefEntry]:
        refs: list[Ref] = []
        for raw in plan.sources:
            ref = parse_ref(raw)
            if ref is None:
                raise ToolError(f"experiment.from: {raw!r} is not a ref such as F-01 or D-04")
            refs.append(ref)
        found = await self.refs.resolve(ctx, scope, refs) if refs else []
        missing = [row.raw for row in found if row.entry is None]
        if missing:
            raise ToolError(f"experiment.from: this project has no {', '.join(missing)}")
        return [row.entry for row in found if row.entry is not None]

    async def check(self, call: ToolContext, scope: str, plan: Plan) -> None:
        if call.task.created_by.get("source") == AUTOMATION_SOURCE:
            raise ToolError("Not in work that started by itself. " + OWNER_DECIDES)
        # What was started is a fact, so nobody is asked; the owner's own "never" still counts.
        write = ActionRequest(
            call.bot.id, call.run.id, "record.write", scope, action=ResearchAction.ARCHIVE_WRITE
        )
        if evaluate(call.bot, write, self.clock.now()).result == "deny":
            raise ToolError("The owner does not let this bot write experiment records")
        idea, variant, parent = await self._find(call.tenant, scope, plan)
        if idea is None and not plan.idea_title:
            raise ToolError(
                f"This project has no idea {plan.idea}. Give idea_title to open it, or use the "
                "slug of one from research.ideas"
            )
        if plan.parent and parent is None:
            raise ToolError(
                f"There is no variant {plan.parent}. Name one of this idea, or one of another idea "
                "as idea/variant; research.ideas lists them"
            )
        await self._sources(call.tenant, scope, plan)
        if self.records is None or plan.expect or not (parent or variant):
            return
        if variant is not None:
            if variant.parent_id is None:
                return
            known = await self.records.get(call.tenant, scope, "variant", variant.id)
            if known is not None and known.notes.get("expect"):
                return
        raise ToolError(_EXPECT)

    async def _expected(
        self, ctx: TenantContext, scope: str, plan: Plan, variant_id: UUID, first: bool
    ) -> str | None:
        """Keep what was expected before the first run. Later it is not rewritten."""
        if self.records is None or not plan.expect:
            return None
        known = await self.records.get(ctx, scope, "variant", variant_id)
        notes = dict(known.notes) if known else {}
        if notes.get("expect"):
            return None if notes["expect"] == plan.expect else _KEPT
        notes = {"hypothesis": plan.why, **notes, "expect": plan.expect}
        if not first:
            notes["expect_late"] = True
        made = known or ExpRecord(scope, "variant", variant_id)
        try:
            await self.records.save(
                ctx,
                replace(made, notes=notes),
                self.clock.now(),
                expected=known.version if known else None,
            )
        except (ExpRecordConflict, InvalidExpRecord):
            return "the expectation was not saved; add it with research.read and the record notes"
        return None

    async def record(self, call: ToolContext, scope: str, plan: Plan, started: Started) -> Recorded:
        ctx, notes = call.tenant, list[str]()
        by: JsonObject = {"kind": "bot", "id": str(call.bot.id), "via": "device.run"}
        with research_actor(self.clock, "bot", call.bot.id):
            idea, variant, parent = await self._find(ctx, scope, plan)
            sources = await self._sources(ctx, scope, plan)
            # Said once: a new idea starts with the reason, a later run carries its own.
            why = "" if idea is None else plan.why
            try:
                if idea is None:
                    idea = await self.archive.create_idea(
                        ctx, scope, plan.idea, plan.idea_title, origin=plan.why, created_by=by
                    )
                    await self._link(ctx, "idea", idea.id, sources)
                if variant is None:
                    variant = await self.archive.derive(
                        ctx,
                        idea.id,
                        plan.variant,
                        plan.title,
                        parent_id=parent.id if parent else None,
                        change_summary=plan.change,
                        code_refs=await self._code(ctx, scope, plan, started),
                        created_by=by,
                    )
                    await self._link(ctx, "variant", variant.id, sources)
            except ResearchConflict:
                raise ToolError("Someone else just recorded this experiment. Try again") from None
            except InvalidResearch as error:
                raise ToolError(f"experiment: invalid {error}") from None
            if not sources and not await self.archive.store.links(ctx, src_id=variant.id):
                notes.append(_NO_SOURCE)
            code = started.code
            if code is None:
                notes.append(_NO_CODE)
            elif code.dirty:
                notes.append(_DIRTY)
            # A command put on record later (device.job) had been running for a while.
            fresh = self.clock.now() - started.at < timedelta(minutes=2)
            first = fresh and not await self.runs.store.for_variant(ctx, variant.id)
            if (said := await self._expected(ctx, scope, plan, variant.id, first)) is not None:
                notes.append(said)
            run_id = await self._run(ctx, scope, plan, started, variant.id, by, why)
        return Recorded(run_id, variant.id, f"{idea.slug}/{variant.slug}", tuple(notes))

    async def _link(
        self, ctx: TenantContext, kind: str, key: UUID, sources: list[RefEntry]
    ) -> None:
        for row in sources:
            if row.id != key:
                await self.archive.link(
                    ctx, kind, key, row.kind, "source", dst_id=row.id, origin="field"
                )

    async def _code(
        self, ctx: TenantContext, scope: str, plan: Plan, started: Started
    ) -> tuple[JsonObject, ...]:
        code = started.code
        if code is None or not plan.files:
            return ()
        repo = await self._repo(ctx, scope, code, started)
        made: list[JsonObject] = []
        for name in plan.files:
            full = posixpath.normpath(posixpath.join(started.cwd.replace("\\", "/"), name))
            path = posixpath.relpath(full, code.root)
            if not path.startswith(".."):
                role = "config" if path.endswith((".yaml", ".yml", ".json", ".toml")) else "impl"
                made.append(
                    {"repo": str(repo.id), "commit": code.commit, "path": path, "role": role}
                )
        return tuple(made)

    async def _repo(self, ctx: TenantContext, scope: str, code: Code, started: Started) -> Repo:
        rows = await self.archive.store.repos(ctx, scope)
        for row in rows:
            if row.device_id == started.device.id and row.path == code.root:
                return row
        name = posixpath.basename(code.root) or "repo"
        if any(row.name == name for row in rows):
            name = f"{name} ({started.device.name})"
        if any(row.name == name for row in rows):
            name = f"{name} {code.root}"
        return await self.archive.store.save_repo(
            ctx,
            Repo(self.ids(), scope, name[:120], started.device.id, code.root, None),
            self.clock.now(),
        )

    async def _run(
        self,
        ctx: TenantContext,
        scope: str,
        plan: Plan,
        started: Started,
        variant_id: UUID,
        by: JsonObject,
        why: str,
    ) -> UUID:
        key, now, code = self.ids(), self.clock.now(), started.code
        config: JsonObject = {} if plan.epochs is None else {"epochs": plan.epochs}
        await self.experiments.create(
            ctx,
            ExperimentDraft(
                key,
                scope.rsplit("project:", 1)[-1],
                started.label[:200],
                config,
                ("background",),
                host=started.device.name[:255],
                device_id=started.device.id,
            ),
            now,
        )
        if plan.look_at:
            await self.experiments.update(
                ctx, key, ExperimentChanges(summary={LOOK_AT: [*plan.look_at]}), now
            )
        snapshot: JsonObject = {
            "command": started.command,
            "host": started.device.name,
            "config": config,
        }
        if why:
            snapshot["note"] = why
        if started.gpus:
            snapshot |= {"gpus": [*started.gpus], "gpu_name": started.gpu_name}
        if code is not None:
            snapshot["git"] = {
                "commit": code.commit,
                "branch": code.branch,
                "dirty": bool(code.dirty),
                "changed": list(code.dirty),
            }
        await self.runs.register(
            ctx,
            key,
            variant_id=variant_id,
            snapshot=snapshot,
            launched_by={"kind": "bot", "id": by["id"], "via": "background"},
        )
        return key

    async def context(self, call: ToolContext, scope: str, made: Recorded) -> JsonObject:
        ctx = call.tenant
        said: JsonObject = {
            "project": scope.rsplit("project:", 1)[-1],
            "name": made.ref,
            "variant_id": str(made.variant_id),
            "parent": await self._parent(ctx, made.variant_id),
        }
        if self.rules is not None:
            said["stop_rules"] = [*await self.rules.applicable(ctx, scope, made.variant_id)]
            said["baselines"] = [
                {"code": b.code, "metrics": dict(b.metrics)}
                for b in (await self.rules.findings.baselines(ctx, scope))[:200]
            ]
        return said

    async def _parent(self, ctx: TenantContext, variant_id: UUID) -> JsonObject:
        """The numbers of the run this one is compared with, by metric and step."""
        parent = (await self.archive.store.get_variant(ctx, variant_id)).parent_id
        if parent is None:
            return {}
        for run in await self.runs.store.for_variant(ctx, parent):
            if run.outcome == "invalid" or run.end_reason != "finished":
                continue
            keys = [k.key for k in await self.experiments.keys(ctx, run.experiment_id)]
            found = await self.experiments.series(ctx, run.experiment_id, keys[:40], 200)
            if found:
                return {key: {str(p.step): p.value for p in line} for key, line in found.items()}
        return {}

    async def over(self, call: ToolContext, run_id: UUID, status: str) -> None:
        end: ExperimentStatus = _ENDS.get(status, "failed")
        await self.experiments.update(
            call.tenant, run_id, ExperimentChanges(status=end), self.clock.now()
        )
        await self.runs.close_from_experiment(call.tenant, run_id, end)

    async def drop(self, call: ToolContext, run_id: UUID) -> None:
        await self.experiments.delete(call.tenant, run_id)
