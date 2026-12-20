import json
from collections import Counter
from pathlib import Path
from uuid import UUID

import pytest

from mantle.bench.cli import main
from mantle.bench.dataset import SIZES, generate
from mantle.bench.http_reads import measure_reads
from mantle.bench.identity import IDENTITY_OPERATIONS


def test_smoke_dataset_is_reproducible_and_tenant_consistent(tmp_path: Path) -> None:
    output = tmp_path / "fixtures.jsonl"
    assert main(["generate", "--output", str(output)]) == 0
    rows = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
    assert rows == list(generate(SIZES["smoke"]))
    assert Counter(row["type"] for row in rows) == {"user": 2, "scope": 6, "memory_item": 20}
    assert SIZES["reference"].users == 20
    assert SIZES["reference"].memory_per_user == 100_000

    users = {row["id"] for row in rows if row["type"] == "user"}
    scopes = {row["id"]: row for row in rows if row["type"] == "scope"}
    for row in rows:
        if row["type"] == "scope":
            assert row["owner_id"] in users
        if row["type"] == "memory_item":
            assert UUID(row["id"]).version == 7
            assert scopes[row["scope_id"]]["owner_id"] == row["owner_id"]


@pytest.mark.parametrize(("p95", "expected"), [(11, 0), (11.1, 1), (50, 1)])
def test_check_reports_regression_and_hard_budget(
    tmp_path: Path, p95: float, expected: int
) -> None:
    baseline, results, output = (tmp_path / name for name in ("base", "result", "report"))
    baseline.write_text(
        json.dumps({"p95_ms": {"/v1/health": 10, "/v1/openapi.json": 10}}), encoding="utf-8"
    )
    results.write_text(
        json.dumps({"p95_ms": {"/v1/health": p95, "/v1/openapi.json": 10}}), encoding="utf-8"
    )
    budgets = Path(__file__).resolve().parents[2] / "bench" / "budgets.json"
    assert (
        main(
            [
                "check",
                "--results",
                str(results),
                "--baseline",
                str(baseline),
                "--budgets",
                str(budgets),
                "--output",
                str(output),
            ]
        )
        == expected
    )
    assert bool(json.loads(output.read_text(encoding="utf-8"))["failures"]) == bool(expected)


def test_http_measurement_rejects_non_loopback_endpoint() -> None:
    with pytest.raises(ValueError, match="loopback"):
        measure_reads("http://192.0.2.1:8000", samples=1)


def test_identity_check_applies_regression_and_requires_matching_coverage(tmp_path: Path) -> None:
    result = tmp_path / "result.json"
    baseline = tmp_path / "baseline.json"
    output = tmp_path / "check.json"
    public = {"p95_ms": {"/v1/health": 10, "/v1/openapi.json": 10}}
    identity = dict.fromkeys(IDENTITY_OPERATIONS, 10)
    baseline.write_text(json.dumps(public), encoding="utf-8")
    result.write_text(json.dumps({**public, "service_p95_ms": identity}), encoding="utf-8")
    budgets = Path(__file__).resolve().parents[2] / "bench" / "budgets.json"
    args = [
        "check",
        "--results",
        str(result),
        "--baseline",
        str(baseline),
        "--budgets",
        str(budgets),
        "--output",
        str(output),
    ]
    assert main(args) == 2
    baseline.write_text(result.read_text(encoding="utf-8"), encoding="utf-8")
    identity["auth.login"] = 12
    result.write_text(json.dumps({**public, "service_p95_ms": identity}), encoding="utf-8")
    assert main(args) == 1
    failures = json.loads(output.read_text(encoding="utf-8"))["failures"]
    assert failures == ["auth.login p95 regressed 20.00% (limit 10%)"]


@pytest.mark.parametrize(
    ("name", "threshold"),
    [("backlinks_10000", 30), ("board_refresh_8x50000", 300), ("idea_tree_50x500", 80)],
)
def test_research_check_requires_complete_profiles_and_strict_limits(
    tmp_path: Path, name: str, threshold: int
) -> None:
    result = tmp_path / "result.json"
    baseline = tmp_path / "baseline.json"
    budgets = Path(__file__).resolve().parents[2] / "bench/budgets.json"
    public = {"p95_ms": {"/v1/health": 10, "/v1/openapi.json": 10}}
    times = {"backlinks_10000": 20, "board_refresh_8x50000": 200, "idea_tree_50x500": 50}
    report = {**public, "research_p95_ms": times}
    args = ["check", "--results", str(result), "--budgets", str(budgets)]
    result.write_text(json.dumps(report), encoding="utf-8")
    assert main(args) == 0
    baseline.write_text(json.dumps(public), encoding="utf-8")
    compare = [*args, "--baseline", str(baseline)]
    assert main(compare) == 2
    baseline.write_text(json.dumps(report), encoding="utf-8")
    times[name] = threshold - 1
    result.write_text(json.dumps(report), encoding="utf-8")
    assert main(args) == 0
    assert main(compare) == 1
    times[name] = threshold
    result.write_text(json.dumps(report), encoding="utf-8")
    assert main(args) == 1
    del times[name]
    result.write_text(json.dumps(report), encoding="utf-8")
    assert main(args) == 2


def test_automation_check_has_a_strict_budget_and_requires_matching_coverage(
    tmp_path: Path,
) -> None:
    result = tmp_path / "result.json"
    baseline = tmp_path / "baseline.json"
    budgets = Path(__file__).resolve().parents[2] / "bench/budgets.json"
    args = ["check", "--results", str(result), "--budgets", str(budgets)]
    compare = [*args, "--baseline", str(baseline)]
    public = {"p95_ms": {"/v1/health": 10, "/v1/openapi.json": 10}}
    path = "/v1/automation/overview?workspace=research"

    def write(target: Path, times: dict[str, float]) -> None:
        target.write_text(json.dumps({**public, "automation_p95_ms": times}), encoding="utf-8")

    write(result, {path: 119.9})
    assert main(args) == 0
    baseline.write_text(json.dumps(public), encoding="utf-8")
    assert main(compare) == 2
    write(baseline, {path: 100})
    assert main(compare) == 1
    write(result, {path: 110})
    assert main(compare) == 0
    write(result, {path: 120})
    assert main(args) == 1
    write(result, {"/v1/automation/overview": 15})
    assert main(args) == 2
    result.write_text(json.dumps(public), encoding="utf-8")
    assert main(compare) == 2
