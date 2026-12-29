"""What a change says it was made on, and variants made on another idea's (0024 §2.6)."""

from dataclasses import replace
from uuid import UUID

import pytest
from test_research_services import ME, SCOPE, Lab

from mantle.research.records import Records
from mantle.research.starting_point import named, said_start
from mantle.substrate.research_protocol import SIDE_TAG, InvalidResearch
from mantle.substrate.research_records_fakes import InMemoryExpRecordStore

SECOND = SCOPE + "-second"

ENC, OTHER, CONTROL, TWICE_A, TWICE_B = (UUID(int=n) for n in range(1, 6))
KNOWN = named(
    [
        ("encoder", [("geo-s1", ENC), ("both", TWICE_A)]),
        ("rooms", [("swap", OTHER), ("both", TWICE_B)]),
        ("edges", [("rep-lr1e4", CONTROL)]),
    ]
)


@pytest.mark.parametrize(
    ("change", "idea", "found"),
    [
        ("在 encoder/geo-s1 上只加 room_swap=0.5", "rooms", ENC),
        ("在 [[encoder/geo-s1]] 上只加一项", "rooms", ENC),
        ("三向乘积。 底座和对照：encoder/geo-s1，同种子", "rooms", ENC),
        ("在 rep_lr1e4 配置上：谓词打分相乘", "rooms", CONTROL),
        ("只改权重。其余同 geo-s1，种子不变", "rooms", ENC),
        ("相对 geo-s1 只多一项", "rooms", ENC),
        ("Based on encoder/geo-s1, lr 1e-4", "rooms", ENC),
        ("在 both 上只加一项", "encoder", TWICE_A),
        # Two ideas have that short name, and neither is this one.
        ("在 both 上只加一项", "edges", None),
        # Mentioned, not built on.
        ("不训练。geo-s1 和 swap 第 46 轮的输出比较", "edges", None),
        ("新编码器。真正的对照是 geo-s1", "edges", None),
        ("在 encoder/gone 上只加一项", "rooms", None),
        ("在接触几何之上追加朝向，同种子", "rooms", None),
        ("", "rooms", None),
    ],
)
def test_only_a_stated_start_counts(change: str, idea: str, found: UUID | None) -> None:
    assert said_start(change, idea, KNOWN) == found


async def test_a_start_may_be_in_another_idea_of_the_project_only() -> None:
    lab = Lab()
    first = await lab.variant(lr=0.1)
    rooms = await lab.archive.create_idea(ME, SCOPE, "rooms", "Rooms")
    swap = await lab.archive.derive(ME, rooms.id, "swap", "Swap", parent_id=first.id)
    assert swap.parent_id == first.id and dict(swap.config) == {"lr": 0.1}
    with pytest.raises(InvalidResearch, match="parent_id"):
        await lab.archive.update_variant(ME, replace(first, parent_id=swap.id), first.version)
    away = await lab.archive.create_idea(ME, SECOND, "away", "Another project")
    with pytest.raises(InvalidResearch, match="parent_id"):
        await lab.archive.derive(ME, away.id, "v1", "Away", parent_id=first.id)


async def test_a_start_written_in_the_change_is_put_on_record() -> None:
    lab = Lab()
    first = await lab.variant(lr=0.1)
    rooms = await lab.archive.create_idea(ME, SCOPE, "rooms", "Rooms")
    said = await lab.archive.derive(
        ME, rooms.id, "swap", "Swap", change_summary="在 cnn/v1 上只加 room_swap=0.5"
    )
    # The link only: nobody chose to copy the config.
    assert said.parent_id == first.id and dict(said.config) == {}
    none = await lab.archive.derive(ME, rooms.id, "probe", "Probe", change_summary="和 cnn/v1 比较")
    assert none.parent_id is None
    jobs = await lab.archive.create_idea(ME, SCOPE, "ops", "Side jobs", tags=(SIDE_TAG,))
    job = await lab.archive.derive(ME, jobs.id, "j", "Job", change_summary="在 cnn/v1 上读日志")
    assert job.parent_id is None
    away = await lab.archive.create_idea(ME, SECOND, "away", "Another project")
    far = await lab.archive.derive(ME, away.id, "v1", "Away", change_summary="在 cnn/v1 上只加一项")
    assert far.parent_id is None


async def test_the_record_and_config_of_a_variant_made_on_another_idea() -> None:
    lab = Lab()
    first = await lab.variant(lr=0.1, model={"layers": 4})
    rooms = await lab.archive.create_idea(ME, SCOPE, "rooms", "Rooms")
    records = Records(
        InMemoryExpRecordStore(lab.archive.store, {SCOPE}),
        lab.archive,
        None,  # type: ignore[arg-type]
        lab.clock.now,
    )
    swap = await records.derive(
        ME, rooms.id, "swap", "Swap", parent_id=first.id, overrides={"model": {"layers": 6}}
    )
    deeper = await records.derive(ME, rooms.id, "deeper", "Deeper", parent_id=swap.id)
    config, origin = await records.effective_config(ME, SCOPE, deeper)
    assert config == {"lr": 0.1, "model": {"layers": 6}} and origin["lr"] == "v1"
    seen = await records.record(ME, rooms.id, swap.id)
    assert [(v["slug"], v["depth"]) for v in seen["lineage"]] == [("swap", 0), ("deeper", 1)]
    assert seen["lineage"][0]["parent_id"] == str(first.id)
