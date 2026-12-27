"""``run metrics``: curves of runs side by side."""

import json
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import mantle_sdk as sdk
import mantle_sdk._cli as cli
import pytest

OLD, NEW, OTHER, VARIANT = (str(UUID(int=n)) for n in (1, 2, 3, 9))
LOGGED = {
    NEW: {"val/mR_50": {10: 60.5, 20: 61.25}, "train/loss": {10: 1.0}},
    OTHER: {"val/mR_at_50": {20: 59.0, 30: 62.0}},
    OLD: {},
}


def _send(method: str, path: str, body: object) -> tuple[int, object]:
    url = urlsplit(path)
    query = parse_qs(url.query)
    if url.path == "/v1/research/resolve":
        return 200, {"idea_id": VARIANT, "variant_id": VARIANT if "/" in query["ref"][0] else None}
    if url.path == "/v1/research/runs":
        return 200, [{"experiment_id": OLD}, {"experiment_id": NEW}]
    run, what = url.path.split("/")[-2:]
    rows = LOGGED[run]
    if what == "metrics":
        return 200, [
            {"key": k, "points": len(v), "last_step": max(v), "last_value": v[max(v)]}
            for k, v in rows.items()
        ]
    return 200, [
        {"key": k, "steps": list(rows[k]), "values": list(rows[k].values())} for k in query["key"]
    ]


@pytest.fixture(autouse=True)
def _client(monkeypatch: pytest.MonkeyPatch) -> None:
    scope = f"user:{UUID(int=1)}/project:lab"
    monkeypatch.setattr(cli, "connect", lambda _: sdk.connect(scope=scope, transport=_send))


def test_runs_side_by_side(capsys) -> None:
    assert cli.main(["run", "metrics", "a/b", OTHER, "--key", "val/mR@50"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"step\ta/b:val/mR_50\t{OTHER}:val/mR_at_50",
        "10\t60.5\t",
        "20\t61.25\t59",
        "30\t\t62",
    ]
    assert cli.main(["run", "metrics", "a/b", "--key", "val/*", "--last", "1", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["values"] == {"20": 61.25}


def test_what_there_is_to_read(capsys) -> None:
    assert cli.main(["run", "metrics", "a/b"]) == 0
    (row,) = json.loads(capsys.readouterr().out)
    assert row["run_id"] == NEW and [m["key"] for m in row["metrics"]] == [
        "val/mR_50",
        "train/loss",
    ]
    assert cli.main(["run", "metrics", "a/b", "--key", "none"]) == 1
    assert cli.main(["run", "metrics", "idea"]) == 1
