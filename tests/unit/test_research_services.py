"""Research services use one simulated owner, a frozen clock and only in-memory stores."""

from dataclasses import replace
from datetime import timedelta
from itertools import count
from uuid import UUID

import pytest
from pydantic import JsonValue

from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.research.archive import Archive
from mantle.research.auto import Context, Engine
from mantle.research.events import Events
from mantle.research.findings import Findings
from mantle.research.queue import Queues
from mantle.research.rules import Rules
from mantle.research.runs import Runs
from mantle.substrate.bots_fakes import InMemoryBotStore
from mantle.substrate.bots_protocol import BotDraft, RoleTemplate
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.experiments_fakes import InMemoryExperimentStore
from mantle.substrate.research_auto_fakes import InMemoryAutoStore
from mantle.substrate.research_auto_protocol import AutoRule
from mantle.substrate.research_events_fakes import InMemoryEventStore
from mantle.substrate.research_events_protocol import Event, InvalidEvent
from mantle.substrate.research_fakes import InMemoryResearchStore
from mantle.substrate.research_findings_fakes import InMemoryFindingStore
from mantle.substrate.research_findings_protocol import FindingConflict, InvalidFinding
from mantle.substrate.research_protocol import (
    InvalidResearch,
    ResearchConflict,
    ResearchNotFound,
    Variant,
)
from mantle.substrate.research_queue_fakes import InMemoryQueueStore
from mantle.substrate.research_queue_protocol import GpuStatus, InvalidQueue, QueueNotFound
from mantle.substrate.research_rules_fakes import InMemoryRuleStore
from mantle.substrate.research_rules_protocol import InvalidRule
from mantle.substrate.research_runs_fakes import InMemoryRunInfoStore
from mantle.substrate.research_runs_protocol import InvalidRun, RunNotFound

ME, OTHER = TenantContext(UUID(int=10)), TenantContext(UUID(int=11))
SCOPE = f"user:{ME.user_id}/project:vision"
DEVICE, RUN = UUID(int=12), UUID(int=13)


class Lab:
    def __init__(self) -> None:
        self.clock = FakeClock()
        self._ids = count(100)
        self.archive = Archive(InMemoryResearchStore(), self.next_id, self.clock.now)
        self.run_store = InMemoryRunInfoStore()
        self.event_store = InMemoryEventStore()
        self.queue_store = InMemoryQueueStore(self.archive.store)
        self.finding_store = InMemoryFindingStore()
        self.rule_store = InMemoryRuleStore()
        self.auto_store = InMemoryAutoStore()
        self.experiments = InMemoryExperimentStore()
        self.runs = Runs(self.run_store, self.archive.store, self.clock.now)
        self.events = Events(
            self.event_store,
            self.run_store,
            self.experiments,
            self.archive.store,
            self.next_id,
            self.clock.now,
        )
        self.findings = Findings(
            self.finding_store,
            self.archive,
            self.run_store,
            self.experiments,
            self.next_id,
            self.clock.now,
        )
        self.queue = Queues(self.queue_store, self.archive.store, self.next_id, self.clock.now)
        self.bots = InMemoryBotStore(InMemoryEventLog(self.clock))
        self.rules = Rules(
            self.rule_store,
            self.archive.store,
            self.finding_store,
            self.experiments,
            self.next_id,
            self.clock.now,
            self.bots,
        )
        self.engine = Engine(
            self.auto_store, self.queue, self.runs, self.findings, self.next_id, self.clock.now
        )

    async def device_name(self, ctx: TenantContext, device_id: UUID) -> str | None:
        return "GPU box" if (ctx, device_id) == (ME, DEVICE) else None

    async def add_member(self, owner: TenantContext, bot: UUID, scope: str) -> None:
        template = RoleTemplate("reader", 1, "Reader", "", [], [], [], {}, [], {})
        draft = BotDraft(bot, f"reader-{bot.int}", "Reader", "#4f46e5", template, projects=(scope,))
        await self.bots.create(owner, draft, self.clock.now())
        self.rule_store.bots.add((owner.user_id, bot))

    def next_id(self) -> UUID:
        return UUID(int=next(self._ids))

    async def variant(self, **config: JsonValue) -> Variant:
        idea = await self.archive.create_idea(ME, SCOPE, "cnn", "Compare networks")
        variant = await self.archive.derive(ME, idea.id, "v1", "Baseline", config=config)
        self.queue_store.variants.add((ME.user_id, variant.id))
        self.finding_store.variants.add((ME.user_id, variant.id))
        return variant

    async def idle(self) -> None:
        self.queue_store.devices.add((ME.user_id, DEVICE))
        gpu = GpuStatus(DEVICE, 2, "GPU", "gpu-2", 0, 150, 24576)
        await self.queue.report(ME, DEVICE, [gpu])
        await self.queue.report(ME, DEVICE, [gpu])


async def test_derive_inherits_config_and_rejects_cycles_stale_edits_and_missing_bot_summary() -> (
    None
):
    lab = Lab()
    base = await lab.variant(batch_size=8)
    child = await lab.archive.derive(ME, base.idea_id, "v2", "Ablation", parent_id=base.id)
    assert child.config == base.config and child.config is not base.config
    assert (await lab.archive.resolve(ME, "cnn/v2", SCOPE))[1] == child
    assert len(await lab.archive.tree(ME, SCOPE, q="ablATION")) == 1
    with pytest.raises(InvalidResearch, match="parent_id"):
        await lab.archive.update_variant(ME, replace(base, parent_id=child.id), base.version)
    with pytest.raises(InvalidResearch, match="change_summary"):
        await lab.archive.derive(
            ME, base.idea_id, "v3", "Bot", parent_id=base.id, created_by={"kind": "bot"}
        )
    with pytest.raises(ResearchConflict):
        await lab.archive.update_variant(ME, child, child.version + 1)
    with pytest.raises(ResearchNotFound):
        await lab.archive.resolve(OTHER, "cnn/v2", SCOPE)


async def test_run_checkpoint_redaction_and_variant_lifecycle() -> None:
    lab = Lab()
    v = await lab.variant()
    lab.run_store.experiments.add((ME.user_id, RUN))
    lab.run_store.variants.add((ME.user_id, v.id))
    info = await lab.runs.register(
        ME,
        RUN,
        variant_id=v.id,
        snapshot={
            "config": {"nested": {"password": "sentinel"}},
            "env": {"python": "3.12", "unexpected": "sentinel"},
        },
        launched_by={"kind": "user", "via": "sdk", "raw": "sentinel"},
    )
    assert "sentinel" not in repr(info)
    assert (await lab.archive.store.get_variant(ME, v.id)).status == "running"
    point: JsonObject = {"kind": "best_val", "step": 4, "path": "model.bin"}
    saved = await lab.runs.checkpoint(ME, RUN, {**point, "untrusted": "sentinel"})
    assert saved.snapshot["checkpoints"] == [point]
    with pytest.raises(InvalidRun, match="checkpoint"):
        await lab.runs.checkpoint(ME, RUN, {**point, "kind": "other"})
    with pytest.raises(InvalidRun, match="stop_rule_id"):
        await lab.runs.end(ME, RUN, "stopped_by_rule")
    with pytest.raises(RunNotFound):
        await lab.runs.end(OTHER, RUN, "finished")
    await lab.runs.end(ME, RUN, "finished")
    assert (await lab.archive.store.get_variant(ME, v.id)).status == "done"


async def test_claim_lock_requires_approval_and_reproduction_uses_verified_metrics() -> None:
    lab = Lab()
    v = await lab.variant()
    lab.finding_store.experiments.add((ME.user_id, RUN))
    point: JsonObject = {"rule": "best_val", "path": "m.bin", "extra": "sentinel"}
    evaluation = await lab.findings.request_test_eval(ME, v.id, RUN, point)
    assert "extra" not in evaluation.checkpoint
    with pytest.raises(FindingConflict):
        await lab.findings.request_test_eval(ME, v.id, RUN, point)
    with pytest.raises(FindingConflict):
        await lab.findings.test_eval_result(ME, evaluation.id, {"acc": 0.4}, "s", {})
    await lab.findings.decide_test_eval(ME, evaluation.id, True, evaluation.version)
    with pytest.raises(InvalidFinding, match="metrics"):
        await lab.findings.test_eval_result(ME, evaluation.id, {"acc": True}, "s", {})
    done = await lab.findings.test_eval_result(
        ME, evaluation.id, {"acc": 0.4}, "s", {"kind": "user", "secret": "sentinel"}
    )
    assert done.state == "done" and done.executed_by == {"kind": "user"}
    with pytest.raises(FindingConflict):
        await lab.findings.test_eval_result(ME, evaluation.id, {"acc": 0.9}, "s", {})
    benchmark = await lab.findings.register_baseline(
        ME, SCOPE, "base", "reproduced", eval_set="test", test_eval_id=done.id, metrics={"acc": 1.0}
    )
    assert benchmark.metrics == {"acc": 0.4} and benchmark.run_id == RUN


async def test_findings_require_evidence_and_claim_version() -> None:
    lab = Lab()
    v = await lab.variant()
    with pytest.raises(InvalidFinding, match="evidence"):
        await lab.findings.add_finding(
            ME, SCOPE, "result", "Unverified", created_by={"kind": "bot"}
        )
    finding = await lab.findings.add_finding(
        ME, SCOPE, "result", "Initial", evidence=[("variant", v.id)]
    )
    assert finding.code == "F-01"
    claim = await lab.findings.add_claim(ME, SCOPE, "library", "paper", "Better recall")
    checked = await lab.findings.check_claim(
        ME, claim.id, "partial", "Only at high K", claim.version
    )
    assert checked.status == "partial"
    with pytest.raises(FindingConflict):
        await lab.findings.check_claim(ME, claim.id, "consistent", "", claim.version)
    with pytest.raises(InvalidFinding):
        await lab.findings.add_claim(ME, SCOPE, "other", "paper", "Unknown")


async def test_stop_rules_filter_variants_and_reject_unreproduced_baselines() -> None:
    lab = Lab()
    v = await lab.variant()
    ref = await lab.findings.register_baseline(
        ME, SCOPE, "base", "reported", citation="paper", metrics={"acc": 0.6}
    )
    with pytest.raises(InvalidRule, match="baseline"):
        await lab.rules.add(
            ME,
            SCOPE,
            {"op": "below_baseline", "baseline": ref.code, "metric": "acc", "at_step": 10},
        )
    rule = await lab.rules.add(
        ME, SCOPE, {"op": "no_improve", "metric": "acc", "patience": 5}, {"derived_only": True}
    )
    assert await lab.rules.applicable(ME, SCOPE, v.id) == []
    child = await lab.archive.derive(ME, v.idea_id, "v2", "Child", parent_id=v.id)
    assert (await lab.rules.applicable(ME, SCOPE, child.id))[0]["id"] == str(rule.id)
    entry, bot = lab.next_id(), lab.next_id()
    lab.rule_store.entries.add((ME.user_id, entry))
    await lab.add_member(ME, bot, SCOPE)
    doc = await lab.rules.register_doc(ME, SCOPE, entry, "manual", bot_onboarding=True)
    assert (await lab.rules.knowledge(ME, bot, SCOPE))[0]["stale"]
    await lab.rules.mark_read(ME, bot, doc.id)
    assert not (await lab.rules.knowledge(ME, bot, SCOPE))[0]["stale"]


async def test_queue_gpu_leases_and_device_ownership() -> None:
    lab = Lab()
    v = await lab.variant()
    item, _ = await lab.queue.submit(ME, SCOPE, v.id, "train", "/lab")
    with pytest.raises(QueueNotFound):
        await lab.queue.claim(ME, SCOPE, DEVICE)
    await lab.idle()
    claim = await lab.queue.claim(ME, SCOPE, DEVICE)
    assert claim and claim.item.id == item.id and claim.env["CUDA_VISIBLE_DEVICES"] == "2"
    assert claim.env["MANTLE_VARIANT"] == "cnn/v1"
    assert await lab.queue.claim(ME, SCOPE, DEVICE) is None
    lab.clock.advance(timedelta(minutes=11))
    (expired,) = await lab.queue.expire(ME, SCOPE)
    assert expired.state == "failed_to_start"
    assert await lab.queue.claim(ME, SCOPE, DEVICE) is None
    with pytest.raises(InvalidQueue):
        await lab.queue.requeue(ME, item.id, {"command": "unsafe"})
    await lab.queue.requeue(ME, item.id)
    assert await lab.queue.claim(ME, SCOPE, DEVICE) is None  # Pre-expiry samples are stale.
    await lab.idle()
    assert await lab.queue.claim(ME, SCOPE, DEVICE)
    assert (await lab.queue.started(ME, item.id)).state == "running"
    assert (await lab.queue.finished(ME, item.id, 0)).state == "done"


async def test_events_classify_clip_and_deduplicate_before_rules() -> None:
    lab = Lab()
    event = Event(
        lab.next_id(),
        SCOPE,
        "exp.run.error",
        "sdk",
        payload={"message": "CUDA out of memory", "stderr_tail": "sentinel"},
    )
    first = await lab.events.ingest(ME, event)
    assert first.created and first.event.err_class == "oom"
    assert "sentinel" not in repr(first.event)
    assert not (await lab.events.ingest(ME, event)).created
    with pytest.raises(InvalidEvent, match="created_at"):
        await lab.events.ingest(
            ME, replace(event, id=lab.next_id(), created_at=lab.clock.now() + timedelta(hours=1))
        )
    rule = AutoRule(
        lab.next_id(),
        SCOPE,
        "pause",
        {"kind": event.kind, "where": {"err_class": "oom"}},
        ({"do": "hold_queue"},),
        cooldown_s=60,
    )
    await lab.auto_store.save_rule(ME, rule, lab.clock.now())
    preview = await lab.engine.dry_run(ME, rule, [first.event])
    assert preview[0]["actions"] == [{"do": "hold_queue", "would": True}]
    assert not (await lab.queue_store.queue(ME, SCOPE)).held
    (result,) = await lab.engine.handle(ME, Context(first.event))
    assert result.outcome == "done" and (await lab.queue_store.queue(ME, SCOPE)).held
    again = await lab.events.ingest(ME, replace(event, id=lab.next_id()))
    (cooldown,) = await lab.engine.handle(ME, Context(again.event))
    assert cooldown.outcome == "skipped_cooldown"


@pytest.mark.parametrize(
    "tunable,batch",
    [
        (["batch_size"], "9"),
        ([], "9"),
        (["batch_size"], None),
        (["batch_size"], "1"),
        (["batch_size"], "sentinel"),
    ],
)
async def test_oom_rule_halves_only_declared_existing_integer_and_never_exposes_env(
    tunable: list[JsonValue], batch: str | None
) -> None:
    lab = Lab()
    v = await lab.variant(tunable=tunable)
    env: JsonObject = {"HP_UNRELATED": "sentinel"}
    if batch is not None:
        env["HP_BATCH_SIZE"] = batch
    item, _ = await lab.queue.submit(ME, SCOPE, v.id, "train", "/lab", env=env)
    await lab.idle()
    assert await lab.queue.claim(ME, SCOPE, DEVICE)
    await lab.queue.started(ME, item.id)
    await lab.queue.finished(ME, item.id, 1)
    rule = next(r for r in await lab.engine.install_defaults(ME, SCOPE) if r.template == "oom")
    error = Event(
        lab.next_id(),
        SCOPE,
        "exp.run.error",
        "sdk",
        queue_item_id=item.id,
        err_class="oom",
        fingerprint="f" * 12,
    )
    (fired,) = await lab.engine.handle(ME, Context(error), only=rule)
    after = await lab.queue_store.get_item(ME, item.id)
    assert "sentinel" not in repr(fired)
    if tunable and batch == "9":
        assert fired.outcome == "done"
        assert after.state == "queued" and after.env == {
            "HP_BATCH_SIZE": "4",
            "HP_UNRELATED": "sentinel",
        }
        assert await lab.queue.claim(ME, SCOPE, DEVICE) is None  # No samples since the first start.
        await lab.idle()
        retry = await lab.queue.claim(ME, SCOPE, DEVICE)
        assert retry and retry.env["HP_BATCH_SIZE"] == "4"
    else:
        assert fired.outcome == "failed"
        assert after.state == "done" and after.env == env
        assert all(a["do"] != "notify" for a in fired.actions)


async def test_concurrent_replays_cannot_repeat_external_effects() -> None:
    import asyncio

    lab = Lab()
    calls = []

    async def notify(*args: object) -> None:
        calls.append(args)
        await asyncio.sleep(0)

    engine = Engine(
        lab.auto_store, lab.queue, lab.runs, lab.findings, lab.next_id, lab.clock.now, notify=notify
    )
    rule = AutoRule(lab.next_id(), SCOPE, "Alarm", {"kind": "exp.run.error"}, ({"do": "notify"},))
    await lab.auto_store.save_rule(ME, rule, lab.clock.now())
    event = Event(lab.next_id(), SCOPE, "exp.run.error", "sdk")
    results = await asyncio.gather(*(engine.handle(ME, Context(event)) for _ in range(5)))
    assert sum(map(len, results)) == 1 and len(calls) == 1
    assert await engine.handle(ME, Context(event)) == []
    assert len(calls) == 1


async def test_bot_read_cannot_advance_a_document_in_another_project() -> None:
    lab = Lab()
    bot, entry = lab.next_id(), lab.next_id()
    await lab.add_member(ME, bot, SCOPE + "-other")
    lab.rule_store.entries.add((ME.user_id, entry))
    doc = await lab.rules.register_doc(ME, SCOPE, entry, "manual", bot_onboarding=True)
    with pytest.raises(ResearchNotFound):
        await lab.rules.mark_read(ME, bot, doc.id)
    assert await lab.rule_store.reads(ME, bot) == []


async def test_a_baseline_holds_a_full_evaluation() -> None:
    lab = Lab()
    full = {f"metric@{i}": float(i) for i in range(200)}
    saved = await lab.findings.register_baseline(
        ME, SCOPE, "full", "reported", metrics=full, citation="Table 1"
    )
    assert saved.metrics == full
    with pytest.raises(InvalidFinding):
        await lab.findings.register_baseline(
            ME, SCOPE, "more", "reported", metrics={**full, "one more": 1.0}, citation="Table 1"
        )
