"""Viewpoints are proposed for the content at hand; opinions must quote it (0018)."""

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.review import opinions, viewpoints
from mantle.review.service import Pick, Reviews, Subject, letter, places, said
from mantle.runtime.model import ModelUnavailable
from mantle.substrate.bots_fakes import InMemoryBotStore, InMemoryTemplateStore
from mantle.substrate.bots_protocol import BotChanges, BotDraft
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.reviews_fakes import InMemoryReviewStore
from mantle.substrate.reviews_protocol import (
    InvalidReview,
    ReviewConflict,
    ReviewNotFound,
    Session,
)

ME, OTHER = TenantContext(UUID(int=901)), TenantContext(UUID(int=902))
SCOPE = f"user:{ME.user_id}/domain:research/project:lab"
TEXT = "# 先验\n\n共 **1,335** 个场景，划分沿用官方的。\n\n- 长尾谓词按频次重采样。\n"
AUTHOR, CHECKER, SKEPTIC, ELSEWHERE = (UUID(int=n) for n in range(910, 914))


class Bench:
    def __init__(self) -> None:
        self.clock = FakeClock()
        self.serial = iter(range(1000, 2000))
        self.bots = InMemoryBotStore(InMemoryEventLog(self.clock))
        self.store = InMemoryReviewStore({ME.user_id: {AUTHOR, CHECKER, SKEPTIC, ELSEWHERE}})
        self.reviews = Reviews(self.store, self.bots, self.clock, self.id)

    def id(self) -> UUID:
        return UUID(int=next(self.serial))

    async def convene(self, note: str = "") -> Session:
        subject = Subject(
            "research_draft", UUID(int=950), 1, SCOPE, "先验", TEXT, "整理先验", AUTHOR
        )
        return await self.reviews.convene(ME, subject, note)

    async def started(self) -> Session:
        council = (await self.convene()).council
        return await self.reviews.start(
            ME,
            council.id,
            1,
            "",
            [("数字", "能否复算", "", CHECKER), ("误用", "会不会误导", "", SKEPTIC)],
        )

    async def end(self, session: Session, seat: int, *found: tuple[str, int]) -> None:
        task_id = session.seats[seat].task_id
        assert task_id is not None
        task = self.store.tasks[task_id][0]
        raw: JsonObject = {
            "opinions": [
                {"quote": quote, "problem": "问题", "suggestion": "改法", "importance": level}
                for quote, level in found
            ]
        }
        output: JsonObject = {"opinions": list(opinions.read(task.input, raw))}
        self.store.finish(task_id, "done", self.clock.now(), output)
        await self.reviews.store.settle(ME, task_id, self.clock.now())


@pytest.fixture
async def bench() -> Bench:
    made = Bench()
    template = await InMemoryTemplateStore().template("general")
    for key, slug, projects in (
        (AUTHOR, "author", (SCOPE,)),
        (CHECKER, "checker", (SCOPE,)),
        (SKEPTIC, "skeptic", (SCOPE,)),
        (ELSEWHERE, "elsewhere", ()),
    ):
        draft = BotDraft(key, slug, slug, "#334455", template, projects=projects)
        await made.bots.create(ME, draft, made.clock.now())
    return made


def answering(answer: object, seen: list[JsonObject] | None = None) -> Callable[..., object]:
    async def ask(ctx: TenantContext, scope: str, instruction: str, question: str) -> str:
        assert scope == SCOPE and instruction == viewpoints.INSTRUCTION
        if seen is not None:
            seen.append(json.loads(question))
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)

    return ask


def view(lens: str, bot: str = "b2") -> JsonObject:
    return {"lens": lens, "looks_at": lens + "的依据", "why": "因为", "bot": bot}


async def test_viewpoints_come_from_a_model_that_read_this_content(bench: Bench) -> None:
    council = (await bench.convene("盯住数字")).council
    seen: list[JsonObject] = []
    # b1 wrote it, b9 does not exist: both seats go to someone who can take them.
    answer = {"viewpoints": [view("数字复算", "b1"), view("划分泄漏", "b9"), view("误用", "b3")]}
    fenced = "```json\n" + json.dumps(answer, ensure_ascii=False) + "\n```"
    await bench.reviews.plan(ME, council.id, 1, answering(fenced, seen))  # type: ignore[arg-type]
    session = await bench.store.get(ME, council.id)
    assert (session.council.status, session.council.plan_failed) == ("ready", False)
    assert [(s.lens, s.bot_id) for s in session.seats] == [
        ("数字复算", CHECKER),
        ("划分泄漏", SKEPTIC),
        ("误用", SKEPTIC),
    ]
    (question,) = seen
    assert question["content"] == TEXT and question["focus"] == "盯住数字"
    assert question["purpose"] == "整理先验"
    bots = question["bots"]
    assert isinstance(bots, list)
    # Only active bots of this project are offered.
    assert [(b["name"], b["wrote"]) for b in bots if isinstance(b, dict)] == [
        ("author", True),
        ("checker", False),
        ("skeptic", False),
    ]


@pytest.mark.parametrize(
    "answer", [ModelUnavailable(), TimeoutError(), "不会", {"viewpoints": []}, {"viewpoints": [{}]}]
)
async def test_without_an_answer_the_owner_writes_the_viewpoints(
    bench: Bench, answer: object
) -> None:
    council = (await bench.convene()).council
    await bench.reviews.plan(ME, council.id, 1, answering(answer))  # type: ignore[arg-type]
    session = await bench.store.get(ME, council.id)
    assert (session.council.status, session.council.plan_failed) == ("ready", True)
    assert session.seats == ()
    started = await bench.reviews.start(ME, council.id, 2, "", [("数字", "复算", "", CHECKER)])
    assert started.council.status == "reviewing"


async def test_an_author_alone_reviews_and_late_answers_change_nothing(bench: Bench) -> None:
    for bot in (CHECKER, SKEPTIC):
        await bench.bots.update(ME, bot, BotChanges(status="archived"), None, bench.clock.now())
    council = (await bench.convene()).council
    ask = answering({"viewpoints": [view("数字"), view("数字"), view("误用")]})
    await bench.reviews.plan(ME, council.id, 1, ask)  # type: ignore[arg-type]
    seats = (await bench.store.get(ME, council.id)).seats
    assert [(s.lens, s.bot_id) for s in seats] == [("数字", AUTHOR), ("误用", AUTHOR)]
    # A job delivered twice, or after the owner went on, does not propose again.
    await bench.reviews.plan(ME, council.id, 1, ask)  # type: ignore[arg-type]
    assert (await bench.store.get(ME, council.id)).seats == seats


async def test_every_viewpoint_is_a_separate_task_that_knows_only_who_else_looks(
    bench: Bench,
) -> None:
    session = await bench.started()
    tasks = [task for task, _ in bench.store.tasks.values()]
    assert [t.bot_id for t in tasks] == [CHECKER, SKEPTIC]
    for task, lens in zip(tasks, ("数字", "误用"), strict=True):
        assert task.duty == "review.opinion" and task.input["content"] == TEXT
        viewpoint = task.input["viewpoint"]
        assert isinstance(viewpoint, dict) and viewpoint["name"] == lens
        assert task.scope_id is not None and "/agent:" in task.scope_id
    assert tasks[0].input["others"] == ["误用"] and "误导" not in json.dumps(
        tasks[0].input, ensure_ascii=False
    )
    with pytest.raises(ReviewConflict):
        await bench.convene()
    for bot in (ELSEWHERE, UUID(int=999)):
        await bench.store.stop(ME, session.council.id, session.council.version, bench.clock.now())
        session = await bench.convene()
        with pytest.raises(ReviewNotFound):
            await bench.reviews.start(ME, session.council.id, 1, "", [("数", "数", "", bot)])
    with pytest.raises(ReviewNotFound):
        await bench.reviews.start(OTHER, session.council.id, 1, "", [("数", "数", "", CHECKER)])
    with pytest.raises(InvalidReview):
        await bench.reviews.start(ME, session.council.id, 1, "", [])


def answer(*rows: tuple[str, int]) -> JsonObject:
    return {
        "opinions": [
            {"quote": quote, "problem": "p", "suggestion": "s", "importance": level}
            for quote, level in rows
        ]
    }


def test_an_opinion_must_quote_the_text() -> None:
    data: JsonObject = {"content": TEXT}
    # Markdown marks and line breaks may get lost in a copy; words may not change.
    rows = opinions.read(
        data, answer(("共 1,335 个场景", 1), ("没有这句", 3), ("按频次重采样。", 3))
    )
    assert [(r["quote"], r["importance"]) for r in rows] == [
        ("按频次重采样。", 3),
        ("共 **1,335** 个场景", 1),
    ]
    for row in rows:
        start, end = row["start"], row["end"]
        assert isinstance(start, int) and isinstance(end, int)
        assert TEXT[start:end] == row["quote"]
    assert opinions.read(data, {"opinions": []}) == []
    bad: list[JsonObject] = [
        answer(("没有这句", 3)),
        answer(("** ", 3)),
        answer(("划分", 4)),
        answer(*[("划分", 1)] * 11),
        {},
        {"opinions": [], "extra": 1},
    ]
    for raw in bad:
        with pytest.raises(ValueError):
            opinions.check(data, raw)


def test_opinions_about_one_place_share_a_number() -> None:
    spans = {"a:0": (0, 10), "b:0": (2, 9), "c:0": (9, 40), "a:1": (50, 60), "b:1": (8, 11)}
    numbers = opinions.grouped(spans)
    assert numbers["a:0"] == numbers["b:0"] != numbers["c:0"]
    assert numbers["b:1"] == numbers["a:0"] and numbers["a:1"] not in (
        numbers["a:0"],
        numbers["c:0"],
    )
    assert opinions.grouped({}) == {}


async def test_the_letter_holds_only_what_the_owner_ticked(bench: Bench) -> None:
    session = await bench.started()
    await bench.end(session, 0, ("共 1,335 个场景", 3), ("官方", 1))
    session = await bench.store.get(ME, session.council.id)
    # The first opinions are there while another bot still reads.
    assert session.council.status == "reviewing" and len(said(session.seats[0])) == 2
    await bench.end(session, 1, ("1,335 个场景", 2))
    session = await bench.store.get(ME, session.council.id)
    assert session.council.status == "done" and bench.store.notices == [session.council.id]
    first, second = session.seats
    numbers = places(session)
    assert numbers[f"{first.id}:0"] == numbers[f"{second.id}:0"] != numbers[f"{first.id}:1"]
    text, record = letter(
        session, [Pick(first.id, 0), Pick(second.id, 0, " 写明出处 ")], [" 补一张表 ", " "]
    )
    assert text == (
        "1. 原文「共 **1,335** 个场景」\n问题：问题\n改法：改法\n\n"
        "2. 原文「1,335** 个场景」\n要求：写明出处\n\n3. 补一张表"
    )
    assert "官方" not in text
    assert record["lenses"] == [
        {"lens": "数字", "raised": 2, "adopted": 1},
        {"lens": "误用", "raised": 1, "adopted": 1},
    ]
    for picks, own in (
        ([], []),
        ([], ["  "]),
        ([Pick(first.id, 2)], []),
        ([Pick(first.id, 0), Pick(first.id, 0)], []),
        ([Pick(UUID(int=1), 0)], []),
        ([], ["长" * 40_001]),
    ):
        with pytest.raises(InvalidReview):
            letter(session, picks, own)
    # What was adopted before informs, and does not decide, the next proposal.
    await bench.reviews.adopt(ME, session, session.council.version, record)
    bench.clock.advance(timedelta(seconds=1))
    council, seen = (await bench.convene()).council, list[JsonObject]()
    await bench.reviews.plan(ME, council.id, 1, answering("", seen))  # type: ignore[arg-type]
    assert seen[0]["history"] == [
        {"lens": "数字", "raised": 2, "adopted": 1},
        {"lens": "误用", "raised": 1, "adopted": 1},
    ]


async def test_only_a_failed_seat_runs_again(bench: Bench) -> None:
    session = await bench.started()
    council, (first, second) = session.council, session.seats
    assert first.task_id is not None
    with pytest.raises(ReviewConflict):
        await bench.reviews.retry(ME, council.id, first.id)
    bench.store.finish(first.task_id, "failed", bench.clock.now())
    again = await bench.reviews.retry(ME, council.id, first.id)
    assert again.seats[0].status == "queued" and again.seats[0].task_id != first.task_id
    assert again.seats[1] == second
    for ctx, seat in ((OTHER, first.id), (ME, UUID(int=1))):
        with pytest.raises(ReviewNotFound):
            await bench.reviews.retry(ctx, council.id, seat)


async def test_the_next_version_is_read_only_where_it_changed(bench: Bench) -> None:
    session = await bench.started()
    await bench.end(session, 0, ("共 1,335 个场景", 3))
    await bench.end(session, 1, ("官方", 1))
    session = await bench.store.get(ME, session.council.id)
    _, record = letter(session, [Pick(session.seats[0].id, 0)], ["补一张表"])
    sent = await bench.reviews.adopt(ME, session, session.council.version, record)
    new, redo = UUID(int=951), UUID(int=952)
    text = TEXT.replace("1,335", "1,336") + "\n新的一段。\n"
    subject = Subject("research_draft", new, 1, SCOPE, "先验", text, "整理先验", AUTHOR)
    with pytest.raises(ReviewNotFound):  # Nothing came back yet.
        await bench.reviews.follow(ME, subject)
    await bench.store.handed(ME, sent.council.id, redo)
    bench.store.arrive(ME, redo, new)
    for ctx, where in ((OTHER, SCOPE), (ME, SCOPE + "/other")):
        with pytest.raises(ReviewNotFound):
            await bench.reviews.follow(ctx, replace(subject, scope_id=where))
    with pytest.raises(InvalidReview):  # Handed in again unchanged: nothing to read.
        await bench.reviews.follow(ME, replace(subject, content=TEXT))
    planned = len(bench.store.plans)
    bench.clock.advance(timedelta(seconds=1))
    again = await bench.reviews.follow(ME, subject)
    # Whoever asked for the change looks again, at once and without asking a model.
    assert again.council.status == "ready" and len(bench.store.plans) == planned
    assert [(s.lens, s.bot_id, s.task_id) for s in again.seats] == [("数字", CHECKER, None)]
    begun = await bench.reviews.start(
        ME, again.council.id, 1, "", [("数字", "能否复算", "", CHECKER)]
    )
    assert begun.seats[0].task_id is not None
    task = bench.store.tasks[begun.seats[0].task_id][0]
    data = task.input["again"]
    assert isinstance(data, dict)
    assert data["asked"] == [
        {"quote": "共 **1,335** 个场景", "problem": "问题", "suggestion": "改法"},
        {"text": "补一张表"},
    ]
    assert len(data["changes"]) == 2 if isinstance(data["changes"], list) else False
    await bench.end(begun, 0, ("1,336 个场景", 3), ("长尾谓词按频次重采样。", 2), ("# 先验", 1))
    bench.store.finish(begun.seats[0].task_id, "failed", bench.clock.now())
    retried = await bench.reviews.retry(ME, again.council.id, begun.seats[0].id)
    assert retried.seats[0].task_id is not None
    assert bench.store.tasks[retried.seats[0].task_id][0].input["again"] == data


async def test_a_gone_bot_is_replaced_when_the_changes_are_read(bench: Bench) -> None:
    session = await bench.started()
    _, record = letter(session, [], ["补一张表"])
    sent = await bench.reviews.adopt(ME, session, session.council.version, record)
    await bench.store.handed(ME, sent.council.id, UUID(int=952))
    bench.store.arrive(ME, UUID(int=952), UUID(int=951))
    await bench.bots.update(ME, CHECKER, BotChanges(status="archived"), None, bench.clock.now())
    subject = Subject("research_draft", UUID(int=951), 1, SCOPE, "先验", TEXT + "表。", "", AUTHOR)
    seats = (await bench.reviews.follow(ME, subject)).seats
    # Only the owner's words were adopted: every viewpoint looks again.
    assert [(s.lens, s.bot_id) for s in seats] == [("数字", SKEPTIC), ("误用", SKEPTIC)]
