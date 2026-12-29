"""Whoever starts a training names its record; Mantle writes it and follows the epochs (0023)."""

import asyncio
import base64
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from pydantic import JsonValue
from test_agent_looks import ALICE, Look
from test_agent_looks import look as look
from test_background import RUN, iter_ids
from test_research_services import Lab
from test_research_tools import BOT, PROJECT, USER, _world

from mantle.fabric.links import DeviceUnavailable
from mantle.gateway.background_log import LogReader
from mantle.gateway.background_work import EpochWatch
from mantle.gateway.experiment_records import ExperimentRecords
from mantle.runtime.background import BACKGROUND, BACKGROUND_SDK
from mantle.runtime.devices import DeviceView, build_device_tools
from mantle.runtime.epochs import epoch_in, epochs_of, gpus_of, is_service, log_of, workdir
from mantle.runtime.experiment_record import Code, Plan, Recorded, Started, code_of, plan_of
from mantle.runtime.tools import ToolContext, ToolError
from mantle.substrate.background_fakes import InMemoryBackgroundStore
from mantle.substrate.background_protocol import BackgroundCommand
from mantle.substrate.device_access_fakes import InMemoryDeviceAccessStore
from mantle.substrate.experiments_fakes import InMemoryExperimentStore
from mantle.substrate.research_records_fakes import InMemoryExpRecordStore
from mantle.substrate.research_refs_fakes import InMemoryResearchRefs
from mantle.substrate.research_refs_protocol import RefCard, RefEntry

GPU, HEAD = UUID(int=71), "a" * 40
RESUME = (
    "cd /data/ssg && python tools/resume_train.py --from 66 --to 100 --lr 1e-4 "
    "> agent/logs/rep.log 2>&1"
)


# --- epochs ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("log", "found"),
    [
        ("Epoch 3/100 loss 0.2\nEpoch 4/100 loss 0.1\n", (4, 100)),
        ("[epoch 7] mR 0.2", (7, None)),
        ("ep=12 of 40", (12, 40)),
        ("epoch: [5/20][300/900] loss 1.2", (5, 20)),
        ("Epoch 9 done\nbest epoch 4 mR 0.41", (9, None)),
        ("Epoch 9/5", (9, None)),
        ("steps 100/200, deep 3, sweep 4", None),
        ("", None),
    ],
)
def test_the_last_epoch_a_log_names_counts(log: str, found: tuple[int, int | None] | None) -> None:
    assert epoch_in(log) == found


def test_a_command_says_where_it_writes_and_how_long_it_runs() -> None:
    assert log_of(RESUME, "/root") == "/data/ssg/agent/logs/rep.log"
    assert workdir(RESUME, "/root") == "/data/ssg" and workdir("python a.py", "/w") == "/w"
    assert epochs_of(RESUME) == 100 and epochs_of("python t.py --epochs=30") == 30
    assert log_of("python t.py 2>&1 | tee -a out/t.log", "/w") == "/w/out/t.log"
    for own_output in ("python t.py", "python t.py 2>/dev/null", "python t.py > $LOG", "a 2>&1"):
        assert log_of(own_output, "/w") is None
    assert epochs_of("python infer.py --topk 5") is None
    assert is_service("exec ~/env/bin/mantle device sdk queue worker --device d --keep")
    assert not is_service(RESUME) and not is_service("python queue_worker_eval.py")


def test_a_command_may_name_its_gpus() -> None:
    assert gpus_of("CUDA_VISIBLE_DEVICES=1 python t.py --gpu 0") == (1,)
    assert gpus_of("python t.py --gpu 1") == (1,) and gpus_of("t.py --gpu-ids=2,0") == (0, 2)
    assert gpus_of("python t.py --device cuda:3") == (3,)
    # A count, a script's own argument or nothing: the device will tell.
    for unknown in (
        "torchrun --gpus 2 t.py",
        "bash run_arm.sh 0 orient",
        "CUDA_VISIBLE_DEVICES= x",
    ):
        assert gpus_of(unknown) == ()


# --- what the bot says -------------------------------------------------------------------------

SAID: dict[str, JsonValue] = {
    "idea": "contact",
    "idea_title": "显式接触几何",
    "variant": "lr1e4",
    "title": "降低学习率",
    "change": "lr 1e-3 → 1e-4",
    "why": "后期震荡，看看降低学习率能不能稳住",
    "from": ["[[F-01]]", "F-01"],
    "files": ["tools/train.py", "configs/a.yaml", "../elsewhere.py"],
    "epochs": 100,
}


def test_a_plan_is_cleaned_and_its_slugs_are_checked() -> None:
    plan = plan_of(SAID)
    assert plan.sources == ("F-01",) and plan.epochs == 100 and plan.parent == ""
    for key, bad in (("idea", "A b"), ("variant", "../x"), ("parent", "a b")):
        with pytest.raises(ToolError, match=key):
            plan_of({**SAID, key: bad})


async def test_git_says_which_code_runs() -> None:
    said = {"rev-parse": f"/data/ssg\n{HEAD}\nmain\n", "status": ' M a.py\nR  b.py -> "c d.py"\n'}

    async def ask(argv: list[str], folder: str) -> str | None:
        assert folder == "/data/ssg"
        return next(text for word, text in said.items() if word in argv)

    assert await code_of(ask, "/data/ssg") == Code("/data/ssg", HEAD, "main", ("a.py", "c d.py"))
    said["rev-parse"] = "fatal: not a git repository"
    assert await code_of(ask, "/data/ssg") is None


# --- the record --------------------------------------------------------------------------------


class Theirs:
    def __init__(self, store: InMemoryExperimentStore) -> None:
        self.store = store

    def __contains__(self, key: tuple[UUID, UUID]) -> bool:
        found = self.store._experiments.get(key[1])
        return found is not None and found[0] == key[0]


class Desk:
    def __init__(self, call: ToolContext) -> None:
        self.call, self.lab = call, Lab()
        self.experiments = InMemoryExperimentStore(lambda _, device: device == GPU)
        # As in the database, a run needs an experiment and a variant that exist.
        self.lab.run_store.variants = self.lab.archive.store._variants  # type: ignore[attr-defined]
        self.lab.run_store.experiments = Theirs(self.experiments)  # type: ignore[assignment]
        entry = RefEntry("finding", UUID(int=81), "F-01", "后期震荡")
        self.refs = InMemoryResearchRefs({(USER.user_id, PROJECT): [RefCard(entry, "", {})]})
        self.records = ExperimentRecords(
            self.lab.archive, self.lab.runs, self.experiments, self.refs, self.lab.clock,
            self.lab.next_id,
        )  # fmt: skip

    def started(self, code: Code | None = None) -> Started:
        device = DeviceView(GPU, "SSG3090", True, frozenset())
        now = self.lab.clock.now()
        return Started("降低学习率", RESUME, "/data/ssg", device, now, code)

    async def record(self, plan: Plan, code: Code | None = None) -> Recorded:
        await self.records.check(self.call, PROJECT, plan)
        return await self.records.record(self.call, PROJECT, plan, self.started(code))


@pytest.fixture
async def desk() -> Desk:
    return Desk((await _world()).ctx)


async def test_idea_variant_sources_code_and_run_are_all_written(desk: Desk) -> None:
    assert desk.records.project(desk.call) == PROJECT
    made = await desk.record(plan_of(SAID), Code("/data/ssg", HEAD, "main"))
    store = desk.lab.archive.store
    variant = await store.get_variant(USER, made.variant_id)
    idea = await store.get_idea(USER, variant.idea_id)
    assert (made.ref, made.notes) == ("contact/lr1e4", ())
    assert idea.title == "显式接触几何" and idea.origin == SAID["why"]
    assert idea.created_by["id"] == str(BOT) and variant.created_by["via"] == "device.run"
    # The reason is said once, and what the sources say is linked, not copied.
    assert variant.change_summary == "lr 1e-3 → 1e-4"
    # Only files of the repository, each at the commit that runs.
    assert [(c["path"], c["commit"], c["role"]) for c in variant.code_refs] == [
        ("tools/train.py", HEAD, "impl"),
        ("configs/a.yaml", HEAD, "config"),
    ]
    (repo,) = await store.repos(USER, PROJECT)
    assert (repo.path, repo.device_id) == ("/data/ssg", GPU)
    for key in (idea.id, variant.id):
        links = await store.links(USER, src_id=key)
        assert UUID(int=81) in {link.dst_id for link in links}
    (run,) = await desk.lab.run_store.for_variant(USER, variant.id)
    assert run.experiment_id == made.run_id
    assert "note" not in run.snapshot and "gpus" not in run.snapshot
    assert run.snapshot["command"] == RESUME and run.snapshot["git"]["commit"] == HEAD


async def test_a_known_variant_gets_another_run_and_stays_as_it_is(desk: Desk) -> None:
    first = await desk.record(plan_of(SAID))
    second = await desk.record(plan_of({**SAID, "title": "别的", "change": "别的", "from": []}))
    assert second.variant_id == first.variant_id and second.run_id != first.run_id
    variant = await desk.lab.archive.store.get_variant(USER, first.variant_id)
    assert variant.title == "降低学习率"
    runs = await desk.lab.run_store.for_variant(USER, variant.id)
    assert len(runs) == 2
    [later] = [run for run in runs if run.experiment_id == second.run_id]
    assert later.snapshot["note"] == SAID["why"]
    # What is missing is said, so the bot can add it.
    assert any("git" in note for note in first.notes)
    changed = await desk.record(plan_of(SAID), Code("/data/ssg", HEAD, "main", ("a.py",)))
    assert any("uncommitted" in note for note in changed.notes)
    bare = await desk.record(plan_of({**SAID, "variant": "bare", "from": []}))
    assert any("no finding or document" in note for note in bare.notes)


@pytest.mark.parametrize(
    ("more", "why"),
    [
        ({"idea_title": ""}, "no idea contact"),
        ({"parent": "v0"}, "no variant v0"),
        ({"from": ["F-99"]}, "F-99"),
        ({"from": ["随便写的"]}, "not a ref"),
    ],
)
async def test_what_cannot_be_recorded_is_said_before_anything_starts(
    desk: Desk, more: dict[str, JsonValue], why: str
) -> None:
    with pytest.raises(ToolError, match=why):
        await desk.records.check(desk.call, PROJECT, plan_of({**SAID, **more}))
    assert await desk.lab.archive.store.ideas(USER, PROJECT) == []


async def test_a_change_made_on_another_ideas_variant_counts_from_there(desk: Desk) -> None:
    first = await desk.record(plan_of(SAID))
    desk.records.records = InMemoryExpRecordStore(desk.lab.archive.store, {PROJECT})
    ref = f"{SAID['idea']}/{SAID['variant']}"
    rooms = {**SAID, "idea": "rooms", "idea_title": "Rooms", "variant": "swap", "from": []}
    expect = [{"metric": "val/top1", "dir": "up", "role": "main", "why": "seen before"}]
    for more in ({"parent": ref}, {"change": f"在 {ref} 上只加 room_swap"}):
        # Compared with another version, so what should change is said first.
        with pytest.raises(ToolError, match="experiment.expect"):
            await desk.records.check(desk.call, PROJECT, plan_of({**rooms, **more}))
        said = plan_of(
            {**rooms, **more, "expect": expect, "variant": f"v{len(more)}{list(more)[0]}"}
        )
        await desk.records.check(desk.call, PROJECT, said)
        made = await desk.record(said)
        variant = await desk.lab.archive.store.get_variant(USER, made.variant_id)
        assert variant.parent_id == first.variant_id
    for bad in ("a b/v1", "contact/", "a/b/c"):
        with pytest.raises(ToolError, match="parent"):
            plan_of({**rooms, "parent": bad})


async def test_the_owners_never_and_other_projects_are_respected() -> None:
    rule = {"class": "record.write", "action": "research.archive.write", "decision": "deny"}
    desk = Desk((await _world(rule)).ctx)
    with pytest.raises(ToolError, match="does not let"):
        await desk.records.check(desk.call, PROJECT, plan_of(SAID))
    away = replace(desk.call, task=replace(desk.call.task, scope_id=f"user:{USER.user_id}"))
    assert desk.records.project(away) is None


# --- the tools ---------------------------------------------------------------------------------


class Clerk:
    def __init__(self) -> None:
        self.scope: str | None = PROJECT
        self.plans: list[tuple[Plan, Started]] = []
        self.dropped: list[UUID] = []
        self.ended: list[tuple[UUID, str]] = []
        self.refuse = ""

    def project(self, call: ToolContext) -> str | None:
        return self.scope

    async def check(self, call: ToolContext, scope: str, plan: Plan) -> None:
        if self.refuse:
            raise ToolError(self.refuse)

    async def record(self, call: ToolContext, scope: str, plan: Plan, started: Started) -> Recorded:
        self.plans.append((plan, started))
        return Recorded(UUID(int=61), UUID(int=62), "contact/lr1e4", ("no code version",))

    async def context(self, call: ToolContext, scope: str, made: Recorded) -> dict[str, JsonValue]:
        return {"variant_id": "v"}

    async def over(self, call: ToolContext, run_id: UUID, status: str) -> None:
        self.ended.append((run_id, status))

    async def drop(self, call: ToolContext, run_id: UUID) -> None:
        self.dropped.append(run_id)


@pytest.fixture
async def desk_tools(look: Look) -> AsyncIterator[tuple[InMemoryBackgroundStore, Clerk]]:
    store, clerk, calls = InMemoryBackgroundStore(lambda ctx, _: ctx == ALICE), Clerk(), look.calls
    for tool in build_device_tools(
        bridge=look.bridge,  # type: ignore[arg-type]
        access=look.access,
        clock=calls._clock,
        ids=iter_ids(),
        permissions=calls._permissions,
        background=store,
        recorder=clerk,
    ):
        calls._registry._tools[tool.name] = tool
    look.bridge.more = {BACKGROUND}
    await look.update(permission_mode={"preset": "full_trust"})
    look.access._bots = calls._bots  # type: ignore[assignment]
    task = await look.tasks.get(ALICE, look.run.task_id)
    assert task is not None
    changed = replace(task, conversation_id=UUID(int=77), scope_id=PROJECT)
    look.tasks._tasks[task.id] = (ALICE.user_id, changed)
    yield store, clerk


type Tools = tuple[InMemoryBackgroundStore, Clerk]


async def test_a_training_does_not_start_without_its_record(look: Look, desk_tools: Tools) -> None:
    store, clerk = desk_tools
    refused = await look("device.run", **RUN)
    assert not refused.ok and "not_experiment" in str(refused.error)
    clerk.refuse = "This project has no F-99"
    refused = await look("device.run", **RUN, experiment=SAID)
    assert not refused.ok and "F-99" in str(refused.error)
    assert not store.rows and not clerk.plans and look.bridge.calls == []

    clerk.refuse = ""
    started = await look("device.run", **{**RUN, "command": RESUME}, experiment=SAID)
    assert (
        started.ok and "contact/lr1e4" in started.content and "no code version" in started.content
    )
    [row] = store.rows.values()
    assert (row.run_id, row.variant_id, row.epochs) == (UUID(int=61), UUID(int=62), 100)
    assert row.log_path == "/data/ssg/agent/logs/rep.log"
    assert "experiment" not in look.bridge.args


async def test_other_work_only_says_so(look: Look, desk_tools: Tools) -> None:
    store, clerk = desk_tools
    assert (await look("device.run", **RUN, not_experiment=True)).ok
    [row] = store.rows.values()
    assert row.run_id is None and not clerk.plans
    clerk.scope = None
    assert (await look("device.run", **RUN)).ok  # Outside research nothing is asked.
    refused = await look("device.run", **RUN, experiment=SAID)
    assert not refused.ok and "research project" in str(refused.error)


async def test_a_running_training_can_be_recorded_later(look: Look, desk_tools: Tools) -> None:
    store, clerk = desk_tools
    await look("device.run", **RUN, not_experiment=True)
    [row] = store.rows.values()
    key = str(row.id)
    assert not (await look("device.job", action="record", id=key)).ok
    told = await look("device.job", action="record", id=key, experiment={**SAID, "log": "a.log"})
    assert told.ok and "contact/lr1e4" in told.content
    row = store.rows[ALICE.user_id, row.id]
    assert (row.run_id, row.log_path, row.epochs) == (UUID(int=61), "/work/a.log", 100)
    assert clerk.plans[0][1].code is None  # Nobody knows what the code was when it started.
    # Again only corrects where to look.
    told = await look("device.job", action="record", id=key, experiment={**SAID, "epochs": 120})
    assert told.ok and len(clerk.plans) == 1 and store.rows[ALICE.user_id, row.id].epochs == 120
    # One that runs for another project is not recorded this way.
    store.rows[ALICE.user_id, row.id] = replace(row, run_id=None, scope_id=PROJECT + "2")
    assert not (await look("device.job", action="record", id=key, experiment=SAID)).ok
    assert len(clerk.plans) == 1
    # One that is over gets its record too, and the run is over with it.
    store.rows[ALICE.user_id, row.id] = replace(row, run_id=None, status="failed")
    told = await look("device.job", action="record", id=key, experiment=SAID)
    assert told.ok and f"sdk import FILE --run {UUID(int=61)}" in told.content
    assert clerk.ended == [(UUID(int=61), "failed")]


async def test_the_sdk_is_told_its_run_only_where_the_client_can_hand_it_on(
    look: Look, desk_tools: Tools
) -> None:
    store, _ = desk_tools
    old = await look("device.run", **RUN, experiment=SAID)
    assert "must be updated" in old.content and "experiment" not in look.bridge.args
    look.bridge.more = {BACKGROUND, BACKGROUND_SDK}
    ready = await look("device.run", **RUN, experiment=SAID)
    assert "without any setup" in ready.content
    assert look.bridge.args["experiment"] == {
        "run_id": str(UUID(int=61)),
        "scope": PROJECT,
        "variant": "contact/lr1e4",
        "context": {"variant_id": "v"},
    }
    assert [row.records_open for row in store.rows.values()] == [False, True]
    # Every command in the project knows which one it is, so the SDK needs no setting.
    await look("device.run", device="lab", command="ls", cwd="/work")
    assert look.bridge.args["env"] == {"MANTLE_SCOPE": PROJECT}


# --- reading the log ---------------------------------------------------------------------------


class Device:
    """A device with one file and what a command printed itself."""

    def __init__(self) -> None:
        self.file: bytes | None = b"x" * 20_000 + b"\nEpoch 82/100 loss 0.1\n"
        self.cards: JsonValue = None
        self.printed, self.gone, self.asked = "Epoch 3", False, list[tuple[str, dict[str, Any]]]()

    def online(self, owner: UUID, device: UUID) -> frozenset[str] | None:
        return None if self.gone else frozenset({BACKGROUND})

    async def invoke(
        self, owner: UUID, device: UUID, op: str, args: dict[str, Any], **_: object
    ) -> object:
        self.asked.append((op, args))
        if self.gone:
            raise DeviceUnavailable
        if op == "background.look":
            seen = {"gpus": self.cards} if args.get("gpus") and self.cards is not None else {}
            return SimpleNamespace(ok=True, data={"log_tail": self.printed, **seen})
        if self.file is None:
            return SimpleNamespace(ok=False, data=None)
        at = int(args.get("offset", 0))
        part = self.file[at : at + args["length"]]
        data = {"size": len(self.file), "data": base64.b64encode(part).decode()}
        return SimpleNamespace(ok=True, data=data)


def _command(**more: Any) -> BackgroundCommand:
    lab = Lab()
    row = BackgroundCommand(
        UUID(int=91), GPU, BOT, UUID(int=92), UUID(int=93), PROJECT, "训练", RESUME, "/root",
        lab.clock.now(),
    )  # fmt: skip
    return replace(row, **more)


async def _reader(device: Device, *, allowed: bool = True) -> LogReader:
    world = await _world()
    access = InMemoryDeviceAccessStore(lambda ctx, _: ctx == USER, world.bots)

    async def use(*args: object, **_: object) -> str | None:
        assert args[4] == BOT  # The bot's own right, not the owner's.
        return "/data" if allowed else None

    access.use = use  # type: ignore[method-assign,assignment]
    return LogReader(device, access, iter_ids())  # type: ignore[arg-type]


async def test_the_end_of_the_file_it_writes_is_read_with_the_bots_right() -> None:
    device = Device()
    text = await (await _reader(device)).tail(USER, _command())
    assert text and text.endswith("Epoch 82/100 loss 0.1\n") and len(text) <= 16_000
    assert {args["path"] for op, args in device.asked} == {"/data/ssg/agent/logs/rep.log"}
    assert {args["allowed_root"] for _, args in device.asked} == {"/data"}
    # Not allowed, or not there: what it printed itself is all there is.
    device.asked.clear()
    assert await (await _reader(device, allowed=False)).tail(USER, _command()) == "Epoch 3"
    assert [op for op, _ in device.asked] == ["background.look"]
    device.file = None
    assert await (await _reader(device)).tail(USER, _command()) == "Epoch 3"
    device.gone = True
    assert await (await _reader(device)).tail(USER, _command()) is None


async def test_epochs_are_followed_and_give_an_end() -> None:
    device, lab = Device(), Lab()
    store = InMemoryBackgroundStore(lambda ctx, _: ctx == USER)
    row = _command(started_at=lab.clock.now())
    await store.start(USER, row)
    watch = EpochWatch(device, store, await _reader(device), lab.clock)  # type: ignore[arg-type]
    assert await watch.read(USER, row)
    assert not await watch.read(USER, row)  # Nothing new.
    lab.clock.advance(timedelta(minutes=10))
    device.file = b"Epoch 84/100\n"
    assert await watch.read(USER, row)
    seen = await store.get(USER, row.id)
    assert seen and (seen.epoch, seen.epochs, seen.first_epoch) == (84, 100, 82)
    assert seen.due_at == lab.clock.now() + timedelta(minutes=5) * 17
    # A log without a total: the command said how many.
    device.file = b"[epoch 85] loss\n"
    assert await watch.read(USER, row)
    device.file = b"nothing yet"
    assert not await watch.read(USER, row)


async def test_each_command_is_looked_at_once_a_minute_and_nobody_waits() -> None:
    device, lab = Device(), Lab()
    store = InMemoryBackgroundStore(lambda ctx, _: ctx == USER)
    row = _command(started_at=lab.clock.now())
    await store.start(USER, row)
    watch = EpochWatch(device, store, await _reader(device), lab.clock)  # type: ignore[arg-type]
    device.gone = True
    watch.look(USER, [row])
    assert not watch._busy  # Offline: tried again when it is back.
    device.gone = False
    watch.look(USER, [row, replace(row, id=UUID(int=94), status="done")])
    watch.look(USER, [row])
    assert len(watch._busy) == 1
    await asyncio.gather(*watch._busy.values())
    assert (await store.get(USER, row.id)).epoch == 82  # type: ignore[union-attr]
    asked = len(device.asked)
    watch.look(USER, [row])
    await asyncio.sleep(0)
    assert len(device.asked) == asked
    await watch.close()


async def test_the_gpus_are_what_the_device_sees() -> None:
    device, lab = Device(), Lab()
    store = InMemoryBackgroundStore(lambda ctx, _: ctx == USER)
    row = _command(started_at=lab.clock.now(), gpus=(0,))
    await store.start(USER, row)
    watch = EpochWatch(device, store, await _reader(device), lab.clock)  # type: ignore[arg-type]
    # An older client, no GPU yet, or nonsense: what the command named stays.
    unknown: list[JsonValue] = [None, [], "x", [{"index": "1"}, 3, {"index": -1}]]
    for device.cards in unknown:
        assert not await watch.place(USER, row)
    device.cards = [{"index": 3, "name": "RTX 3090"}, {"index": 1, "name": "RTX 3090"}]
    assert await watch.place(USER, row) and not await watch.place(USER, row)
    seen = await store.get(USER, row.id)
    assert seen and (seen.gpus, seen.gpu_name) == ((1, 3), "RTX 3090")
