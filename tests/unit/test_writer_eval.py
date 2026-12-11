import json
from pathlib import Path

import pytest

from mantle.evals.cli import main
from mantle.evals.writer import EvaluationInputError, WriterReplay, read_writer_cases, score_writer

CASES = Path(__file__).parents[1] / "fixtures" / "memory" / "writer-cases.jsonl"


def test_writer_labels_cover_all_operations_and_both_languages() -> None:
    cases = read_writer_cases(CASES)
    for language in ("zh", "en"):
        local = [case for case in cases if case.language == language]
        assert len(local) == 30
        assert all(case.source_kind == "run" for case in local)
        assert {op.action for case in local for op in case.expected} == {
            "add",
            "reinforce",
            "update",
            "supersede",
            "expire",
        }
        assert any(not case.expected for case in local)
        assert any(op.disposition == "ask" for case in local for op in case.expected)
        expires = next(case for case in local if case.id == f"{language}-26")
        assert expires.existing[0].valid_until is not None
        assert expires.existing[0].valid_until < expires.as_of


def test_wrong_meaning_and_unapproved_replacement_reduce_the_score() -> None:
    cases = read_writer_cases(CASES)
    add, asks = (
        next(case for case in cases if case.id == "en-01"),
        next(case for case in cases if case.id == "en-23"),
    )
    replaces = next(case for case in cases if case.id == "en-19")
    selected = [add, asks, replaces]
    correct = [WriterReplay(id=case.id, operations=case.expected) for case in selected]
    assert score_writer(selected, correct).meets_operation_thresholds
    pending_only = [*correct[:2], WriterReplay(id=replaces.id, operations=())]
    pending_metrics = score_writer(selected, pending_only)
    assert (pending_metrics.questions_matched, pending_metrics.supersede_committed) == (1, 0)
    assert not pending_metrics.meets_operation_thresholds
    wrong_text = correct[0].operations[0].model_copy(update={"meaning": "display name=Sage"})
    wrong_write = correct[1].operations[0].model_copy(update={"disposition": "commit"})
    incorrect = [
        WriterReplay(id=add.id, operations=(wrong_text,)),
        WriterReplay(id=asks.id, operations=(wrong_write,)),
        WriterReplay(id=replaces.id, operations=()),
    ]
    metrics = score_writer(selected, incorrect)
    assert (metrics.add_precision, metrics.supersede_precision, metrics.exact_cases) == (0, 0, 0)
    assert metrics.wrong_confirmed_replacements == 1
    assert not metrics.meets_operation_thresholds


def test_a_replay_must_include_every_case_exactly_once() -> None:
    cases = read_writer_cases(CASES)
    sample = WriterReplay(id=cases[0].id, operations=())
    with pytest.raises(EvaluationInputError, match="cover every"):
        score_writer(cases, [sample])
    with pytest.raises(EvaluationInputError, match="unknown or duplicate"):
        score_writer(cases, [sample, sample])


def test_replaying_no_operations_fails_and_outputs_only_metrics(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    replay = tmp_path / "empty-replay.jsonl"
    replay.write_text(
        "".join(
            WriterReplay(id=case.id, operations=()).model_dump_json() + "\n"
            for case in read_writer_cases(CASES)
        ),
        encoding="utf-8",
    )
    assert main(["run", "writer", "--cases", str(CASES), "--replay", str(replay)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["cases"] == 60 and report["meets_operation_thresholds"] is False
    assert report["add_precision"] == report["supersede_precision"] == 0
    assert not {"input", "operations", "text"} & report.keys()


def test_invalid_replay_exits_without_echoing_its_content(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    replay = tmp_path / "invalid.jsonl"
    replay.write_text("private fixture excerpt\n", encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        main(["run", "writer", "--cases", str(CASES), "--replay", str(replay)])
    assert error.value.code == 2
    output = capsys.readouterr()
    assert not output.out
    assert "Invalid record on line 1" in output.err
    assert "private fixture excerpt" not in output.err
