import json
from collections import Counter
from pathlib import Path
from uuid import UUID

import pytest

from mantle.bench.cli import main
from mantle.bench.dataset import SIZES, generate
from mantle.bench.http_reads import measure_reads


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
