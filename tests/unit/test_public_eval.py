"""The public harness never downloads fixtures in CI or sends evidence labels to rankers."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path

import pytest

from mantle.core.fakes import FakeClock
from mantle.evals import longmem
from mantle.evals.writer import EvaluationInputError
from mantle.evaluate import main, rank_sessions
from mantle.ops.timers import Timers
from mantle.substrate.evaluations_protocol import EVAL_RUN, scheduled_week
from mantle.substrate.jobs_fakes import InMemoryJobQueue


def _fixture(monkeypatch: pytest.MonkeyPatch) -> bytes:
    rows = []
    for kind in longmem.TYPES:
        for prefix in ("test", "test_abs", "duplicate"):
            rows.append(
                {
                    "question_id": kind + "_" + prefix,
                    "question_type": kind,
                    "question": "Which city?",
                    "answer": "hidden-answer",
                    "haystack_session_ids": [
                        "private-a",
                        "private-a" if prefix == "duplicate" else "private-b",
                    ],
                    "haystack_sessions": [
                        [{"content": "Bright city", "has_answer": True}],
                        [{"content": "Fruit"}],
                    ],
                    "answer_session_ids": ["private-a"],
                }
            )
    raw = json.dumps(rows).encode()
    monkeypatch.setattr(longmem, "SIZE", len(raw))
    monkeypatch.setattr(longmem, "DIGEST", hashlib.sha256(raw).hexdigest())
    monkeypatch.setattr(longmem, "PER_TYPE", 1)
    monkeypatch.setattr(longmem, "COUNT", 6)
    return raw


def test_macro_recall_and_threshold_boundaries() -> None:
    probes = [
        longmem.Probe("city", ("city", "fruit"), frozenset({0, 1})),
        longmem.Probe("fruit", ("city", "fruit"), frozenset({1})),
    ]
    metrics = longmem.score(probes, rank_sessions)
    assert metrics == longmem.PublicScore(2, 750000, 2, 1)
    assert metrics.report(770000)["passed"] is True
    assert metrics.report(770001)["passed"] is False
    with pytest.raises(EvaluationInputError):
        longmem.score(probes, lambda query, sessions, candidates: (0, 0))
    with pytest.raises(EvaluationInputError):
        longmem.score([], rank_sessions)


def test_pinned_download_config_and_report_privacy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    raw = _fixture(monkeypatch)
    path = tmp_path / "data.json"
    monkeypatch.setattr(longmem, "urlopen", lambda url, timeout: BytesIO(raw))
    status = main(["fetch", "longmemeval", "--output", str(path)])
    assert status == 0 and path.read_bytes() == raw
    capsys.readouterr()
    with pytest.raises(EvaluationInputError):
        longmem.download(path)
    assert path.read_bytes() == raw
    config = tmp_path / "run.json"
    config.write_text(json.dumps({"dataset": "data.json"}), encoding="utf-8")
    status = main(["run", "longmemeval", "--config", str(config)])
    out = capsys.readouterr().out
    report = json.loads(out)
    assert status == 0 and report["hit_at_5"] == 6 and report["recall_ppm"] == 1_000_000
    assert all(
        marker not in out for marker in ("private-a", "Which city", "hidden-answer", "Bright city")
    )
    seen = []

    def rank(question, sessions, candidates):
        seen.append((question, sessions))
        return candidates

    longmem.evaluate(path, rank)
    assert seen == [("Which city?", ("Bright city", "Fruit"))] * 6
    previous = tmp_path / "previous.json"
    previous.write_text(out, encoding="utf8")
    monkeypatch.setattr(
        longmem, "evaluate", lambda dataset, rank: longmem.PublicScore(6, 900000, 6, 5)
    )
    status = main(["run", "longmemeval", "--config", str(config), "--previous", str(previous)])
    assert status == 1 and json.loads(capsys.readouterr().out)["delta_points"] == -10
    previous.write_text(json.dumps({**report, "protocol": "other"}), encoding="utf8")
    with pytest.raises(SystemExit):
        main(["run", "longmemeval", "--config", str(config), "--previous", str(previous)])
    with pytest.raises(SystemExit):
        main(["run", "longmemeval", "--config", str(config), "--dataset", str(path)])


def test_corrupt_or_oversized_public_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    raw = _fixture(monkeypatch)
    path = tmp_path / "bad"
    for bad in (raw[:-1], raw + b"x", raw.replace(b"Fruit", b"Pear!")):
        monkeypatch.setattr(longmem, "urlopen", lambda url, timeout, data=bad: BytesIO(data))
        with pytest.raises(EvaluationInputError):
            longmem.download(path)
        assert not path.exists()
    with pytest.raises(EvaluationInputError):
        longmem._select([])


async def test_weekly_schedule_requires_configuration_and_deduplicates() -> None:
    clock = FakeClock(datetime(2026, 12, 14, 2, 59, tzinfo=UTC))
    queue = InMemoryJobQueue()
    for features, public in [(False, True), (True, False)]:
        await Timers(queue, clock, context_enabled=features, public_evaluations=public).tick()
    assert all(job.kind != EVAL_RUN for job in await queue.claim("background", 20, 60, clock.now()))
    timer = Timers(queue, clock, context_enabled=True, public_evaluations=True)
    assert scheduled_week(clock.now()).isoformat() == "2026-12-07"
    await timer.tick()
    await Timers(queue, clock, context_enabled=True, public_evaluations=True).tick()
    jobs = [
        job for job in await queue.claim("background", 20, 300, clock.now()) if job.kind == EVAL_RUN
    ]
    assert len(jobs) == 1 and jobs[0].owner_id is None and jobs[0].payload == {"week": "2026-12-07"}
    clock.advance(timedelta(minutes=1))
    await timer.tick()
    await timer.tick()
    jobs = [
        job for job in await queue.claim("background", 20, 300, clock.now()) if job.kind == EVAL_RUN
    ]
    assert len(jobs) == 1 and jobs[0].payload == {"week": "2026-12-14"}
