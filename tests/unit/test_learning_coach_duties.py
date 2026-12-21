"""The learning coach judges Feynman explanations, interview answers and short answers
(0007 §2, 0009 LS-3-3, LS-5-8, LS-5-9); keyword rules stay as the first pass and fallback."""

import pytest

from mantle.core.protocol import JsonObject
from mantle.learning.duties import DUTIES, validate_output
from mantle.substrate.learning_protocol import InvalidLearning, LearningConflict
from tests.unit.test_learning_exams import ME as EXAM_ME
from tests.unit.test_learning_exams import world as exam_world
from tests.unit.test_learning_practice import ME, world

ID = "00000000-0000-4000-8000-000000000001"


def test_new_duties_are_registered_without_tools() -> None:
    for duty in ("learning.feynman.check", "learning.grade", "learning.interview"):
        assert DUTIES[duty].tools == ()


def test_quotes_must_come_from_the_learner_and_every_ring_is_judged() -> None:
    subject: JsonObject = {"feynman_id": ID}
    data: JsonObject = {**subject, "attempt": 0, "rings": 2, "text": "磁盘页读一次很贵"}
    ok: JsonObject = {
        "feynman_id": ID,
        "attempt": 0,
        "rings": [
            {"idx": 0, "covered": True, "quote": "磁盘页读一次很贵"},
            {"idx": 1, "covered": False, "why": "没讲树为什么矮"},
        ],
    }
    validate_output("learning.feynman.check", subject, data, ok)
    for bad in (
        {**ok, "rings": ok["rings"][:1]},  # type: ignore[index]
        {**ok, "rings": [{"idx": 0, "covered": True, "quote": "编造的原话"}, ok["rings"][1]]},  # type: ignore[index]
        {**ok, "attempt": 1},
        {**ok, "feynman_id": "00000000-0000-4000-8000-000000000002"},
    ):
        with pytest.raises(InvalidLearning):
            validate_output("learning.feynman.check", subject, data, bad)
    interview: JsonObject = {"interview_id": ID}
    idata: JsonObject = {**interview, "turn": 3, "rings": 3}
    validate_output(
        "learning.interview", interview, idata, {"interview_id": ID, "turn": 3, "covered": [0, 2]}
    )
    for bad_turn in ({"turn": 2, "covered": []}, {"turn": 3, "covered": [3]}):
        with pytest.raises(InvalidLearning):
            validate_output(
                "learning.interview", interview, idata, {"interview_id": ID, **bad_turn}
            )


async def test_coach_follow_up_replaces_the_keyword_question() -> None:
    p, nodes, _ = await world()
    talk = await p.start_interview(ME, nodes["B+ 树"].id)
    talk = await p.answer(ME, talk.id, "B+ 树是多叉树", coach=True)
    # The coach decides the follow-up: nothing appended yet, keyword coverage recorded.
    assert talk.finished_at is None and "a" in talk.turns[-1]
    turn = len(talk.turns) - 1
    with pytest.raises(LearningConflict):
        await p.coach_turn(ME, talk.id, turn, "另一段回答", [0], "为什么？")
    talk = await p.coach_turn(ME, talk.id, turn, "B+ 树是多叉树", [0], "那叶子之间怎么连？")
    assert talk.turns[-1] == {"follow_up": "那叶子之间怎么连？"} and 0 in talk.covered
    # When the keyword pass already finds every ring, the interview finishes without waiting.
    talk = await p.answer(ME, talk.id, "叶子链表顺序连起来", coach=True)
    assert talk.passed is True and talk.finished_at is not None
    with pytest.raises(LearningConflict):
        await p.coach_turn(ME, talk.id, len(talk.turns) - 1, "叶子链表顺序连起来", [2], "")
    assert [e.kind for e in await p.store.evidence(ME)] == ["interview_pass"]


async def test_keyword_turn_is_the_fallback_without_a_coach() -> None:
    p, nodes, _ = await world()
    talk = await p.start_interview(ME, nodes["B+ 树"].id)
    talk = await p.answer(ME, talk.id, "B+ 树是多叉树", coach=True)
    with pytest.raises(LearningConflict):
        await p.answer(ME, talk.id, "上一轮的追问还没出来", coach=True)
    with pytest.raises(LearningConflict):
        await p.answer(ME, talk.id, "", hint=True)
    turn = len(talk.turns) - 1
    with pytest.raises(LearningConflict):
        await p.keyword_turn(ME, talk.id, turn=turn, answer="不是这次的回答")
    talk = await p.keyword_turn(ME, talk.id, turn=turn, answer="B+ 树是多叉树")
    assert "follow_up" in talk.turns[-1] and "你还没讲到" in str(talk.turns[-1]["follow_up"])
    with pytest.raises(LearningConflict):
        await p.keyword_turn(ME, talk.id)  # the last turn is no longer an answer


async def test_interview_does_not_queue_coach_after_four_follow_ups() -> None:
    p, nodes, _ = await world()
    talk = await p.start_interview(ME, nodes["B+ 树"].id)
    for _ in range(4):
        talk = await p.answer(ME, talk.id, "还没想好", coach=True)
        talk = await p.keyword_turn(ME, talk.id)
    talk = await p.answer(ME, talk.id, "还是没想好", coach=True)
    assert talk.finished_at is not None and talk.passed is False
    assert sum("follow_up" in turn for turn in talk.turns) == 4


async def test_coach_check_records_rings_and_a_pass() -> None:
    p, nodes, _ = await world()
    item = await p.feynman(ME, nodes["B+ 树"].id)
    saved, hit = await p.explain(ME, item.id, "矮胖的树，读得少")
    assert hit != [0, 1, 2]
    rings: list[JsonObject] = [
        {"idx": i, "covered": True, "quote": "矮胖的树，读得少"} for i in range(len(item.chain))
    ]
    with pytest.raises(LearningConflict):
        await p.coach_check(ME, item.id, 0, "别的讲解", rings)
    checked = await p.coach_check(ME, item.id, 0, "矮胖的树，读得少", rings)
    assert checked.attempts[0]["checked"]["covered"] == list(range(len(item.chain)))  # type: ignore[index]
    assert [e.kind for e in await p.store.evidence(ME)] == ["feynman_pass"]


async def test_short_answer_review_rescores_only_the_open_answer() -> None:
    exams, book, node = await exam_world()
    short = await exams.add_question(
        EXAM_ME,
        book.id,
        0,
        "short",
        {
            "q": "为什么 InnoDB 用 B+ 树？",
            "points": [
                {"label": "磁盘 IO", "rubric": ["IO"]},
                {"label": "范围查询", "rubric": ["范围"]},
            ],
        },
        {},
        node_id=node.id,
    )
    await exams.set_status(EXAM_ME, short.id, True, short.version)
    session = await exams.start(EXAM_ME, "chapter", book_id=book.id, chapter_idx=0)
    result = await exams.answer(EXAM_ME, session.id, short.id, {"text": "树很矮，读盘次数少"})
    assert result.coach_gradable and result.attempt_id and result.part == 0  # no keyword hit
    data = {
        "attempt_id": str(result.attempt_id),
        **await exams.review_input(EXAM_ME, result.attempt_id),
    }
    assert data["rings"] == 2 and data["text"] == "树很矮，读盘次数少"
    output: JsonObject = {
        "attempt_id": str(result.attempt_id),
        "points": [
            {"idx": 0, "covered": True, "quote": "读盘次数少"},
            {"idx": 1, "covered": False, "why": "没提范围查询"},
        ],
        "feedback": "讲到了 IO，漏了范围查询",
    }
    validate_output("learning.grade", {"attempt_id": str(result.attempt_id)}, data, output)
    reviewed = await exams.apply_review(EXAM_ME, result.attempt_id, data, output, "教练")
    assert reviewed.part == 0.5 and reviewed.review and reviewed.review["by"] == "教练"
    # A new answer clears the old grading; the coach grades the new text.
    again = await exams.answer(EXAM_ME, session.id, short.id, {"text": "范围查询顺着叶子读"})
    assert again.final and again.attempt_id == result.attempt_id
    (slot,) = await exams.store.attempts(EXAM_ME, session.id)
    assert slot.review is None
    with pytest.raises(LearningConflict):
        await exams.apply_review(EXAM_ME, result.attempt_id, data, output, "教练")  # stale text
    current = await exams.store.get_session(EXAM_ME, session.id)
    await exams.finish(EXAM_ME, session.id, current.version)
    with pytest.raises(LearningConflict):
        await exams.apply_review(EXAM_ME, result.attempt_id, data, output, "教练")  # finished
    with pytest.raises(LearningConflict):
        await exams.review_input(EXAM_ME, result.attempt_id)
