"""Synthetic pairs test score computation, never serve as personal acceptance data."""

import json
from pathlib import Path

import pytest

from mantle.evals import comparison
from mantle.evals.writer import EvaluationInputError
from mantle.evaluate import compile_turn, main


def _record(index: int) -> dict:
    request = {
        "boundary": {
            "user_id": "00000000-0000-0000-0000-000000000001",
            "bot_scope": "bot:test",
            "projects": [],
        },
        "instructions": "Answer briefly",
        "query": f"Private question {index}",
        "now": "2026-05-01T00:00:00Z",
        "window_tokens": 4096,
        "output_tokens": 500,
    }
    return {
        "session_id": str(index),
        "turn_id": "1",
        "model": "local",
        "octopus_revision": "a" * 40,
        "octopus_messages": [
            {"role": "system", "content": "Large history " * 200},
            {"role": "user", "content": request["query"]},
        ],
        "mantle_request": request,
        "mantle_messages": compile_turn(request)[-1],
        "octopus_answer": "Original reply",
        "mantle_answer": "New reply",
    }


def _save(path: Path, records: list[dict]) -> None:
    path.write_text("".join(json.dumps(item) + "\n" for item in records), encoding="utf-8")


def test_blinding_compilation_quality_and_privacy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    replay = tmp_path / "recording"
    items = [_record(i) for i in range(50)]
    _save(replay, [*items, {**items[0], "turn_id": "2"}])
    monkeypatch.setattr(comparison, "tokenizer", lambda path: len)
    config = tmp_path / "paths.json"
    config.write_text(
        json.dumps(
            {"replay": "recording", "ballot": "review", "key": "secret", "tokenizer": "local"}
        ),
        encoding="utf-8",
    )
    args = ["octopus", "--config", str(config)]
    status = main(["blind", *args])
    assert status == 0
    assert json.loads(capsys.readouterr().out)["ballots"] == 50
    path = tmp_path / "review"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 50 and len({item["question"] for item in rows}) == 50
    assert all(set(row) == {"id", "question", "left", "right", "choice"} for row in rows)
    with pytest.raises(SystemExit):
        main(["blind", *args])
    with pytest.raises(SystemExit):
        main(["run", *args])
    capsys.readouterr()
    for i, row in enumerate(rows):
        row["choice"] = (
            "tie" if i < 25 else ("left" if row["left"] == "Original reply" else "right")
        )
    _save(path, rows)
    status = main(["run", *args])
    output = capsys.readouterr().out
    report = json.loads(output)
    assert status == 0 and report["token_target"] and report["quality_target"]
    assert (report["wins"], report["ties"], report["losses"], report["turns"]) == (0, 25, 25, 51)
    assert "Private question" not in output and "reply" not in output and "session_id" not in output
    rows[0]["choice"] = "left" if rows[0]["left"] == "Original reply" else "right"
    _save(path, rows)
    status = main(["run", *args])
    assert status == 1 and json.loads(capsys.readouterr().out)["losses"] == 26
    _save(path, [rows[0], *rows[:-1]])
    with pytest.raises(SystemExit):
        main(["run", *args])
    rows[0]["left"] = "hidden ballot example 7h46"
    _save(path, rows)
    with pytest.raises(SystemExit):
        main(["run", *args])
    assert "hidden ballot example 7h46" not in capsys.readouterr().err


def test_mismatched_prompt_or_account_cannot_be_scored(tmp_path: Path) -> None:
    fixture = [_record(i) for i in range(50)]
    for sample in (
        fixture[:-1],
        [*fixture, fixture[0]],
        [*fixture[:-1], {**fixture[-1], "model": "different"}],
        [*fixture[:-1], {**fixture[-1], "mantle_messages": fixture[0]["mantle_messages"]}],
        [*fixture[:-1], {**fixture[-1], "octopus_messages": fixture[0]["octopus_messages"]}],
    ):
        _save(tmp_path / "raw", sample)
        with pytest.raises(EvaluationInputError):
            comparison.prepare(
                tmp_path / "raw", tmp_path / "ballot", tmp_path / "key", compile_turn, len
            )
        assert not (tmp_path / "key").exists()
    fixture[-1]["mantle_request"]["boundary"]["user_id"] = "00000000-0000-0000-0000-000000000002"
    _save(tmp_path / "raw", fixture)
    with pytest.raises(EvaluationInputError):
        comparison.prepare(
            tmp_path / "raw", tmp_path / "ballot", tmp_path / "key", compile_turn, len
        )


@pytest.mark.parametrize(("total", "hits", "code"), [(99, 99, 1), (100, 79, 1), (100, 80, 0)])
def test_personal_requires_enough_independent_queries(
    tmp_path: Path, total: int, hits: int, code: int, capsys: pytest.CaptureFixture[str]
) -> None:
    report = tmp_path / "run"
    report.write_text(
        json.dumps(
            {
                "ended_at": "2026-12-12T03:00:00Z",
                "metrics": {
                    "positive": 500,
                    "hits": 499,
                    "independent": total,
                    "independent_hits": hits,
                },
            }
        ),
        encoding="utf-8",
    )
    status = main(["run", "personal", "--report", str(report)])
    assert status == code
    assert json.loads(capsys.readouterr().out)["ready"] == (total >= 100)
