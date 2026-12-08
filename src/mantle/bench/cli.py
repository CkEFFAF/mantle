import argparse
import json
import math
import sys
from http.client import HTTPException
from pathlib import Path

from .dataset import SIZES, generate
from .http_reads import ENDPOINTS, measure_reads


def _numbers(values: object, label: str) -> dict[str, float]:
    if not isinstance(values, dict) or set(values) != set(ENDPOINTS):
        raise ValueError(f"{label} must contain every benchmark endpoint")
    return {path: _number(values[path], label) for path in ENDPOINTS}


def _number(value: object, label: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError(f"{label} must contain positive finite numbers")
    return float(value)


def _read_object(path: Path) -> dict[str, object]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return data


def budget_failures(
    measurements: dict[str, float],
    ceilings: dict[str, float],
    regression_percent: float,
    baseline: dict[str, float] | None = None,
) -> list[str]:
    failures = []
    for path, elapsed in measurements.items():
        ceiling = ceilings[path]
        if elapsed >= ceiling:
            failures.append(f"{path} p95 {elapsed:.3f} ms reached the {ceiling:g} ms budget")
        if baseline is not None:
            growth = (elapsed / baseline[path] - 1) * 100
            if growth > regression_percent and not math.isclose(growth, regression_percent):
                failures.append(
                    f"{path} p95 regressed {growth:.2f}% (limit {regression_percent:g}%)"
                )
    return failures


def _write_report(output: Path | None, data: dict[str, object]) -> None:
    encoded = json.dumps(data, indent=2) + "\n"
    if output is None:
        sys.stdout.write(encoded)
    else:
        output.write_text(encoded, encoding="utf-8")


def _commands() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mantle-bench")
    commands = parser.add_subparsers(dest="command", required=True)
    dataset = commands.add_parser("generate", help="stream synthetic fixtures to a JSONL file")
    dataset.add_argument("--size", choices=SIZES, default="smoke")
    dataset.add_argument("--output", type=Path, required=True)

    run = commands.add_parser("run", help="measure HTTP reads against the local Mantle server")
    run.add_argument("--base-url", default="http://127.0.0.1:8000")
    run.add_argument("--samples", type=int, default=50)
    check = commands.add_parser("check", help="compare previously recorded timings")
    check.add_argument("--results", type=Path, required=True)
    for command in (run, check):
        command.add_argument("--budgets", type=Path, default=Path("bench/budgets.json"))
        command.add_argument("--baseline", type=Path)
        command.add_argument("--output", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _commands().parse_args(argv)
    try:
        if args.command == "generate":
            with args.output.open("w", encoding="utf-8", newline="\n") as output:
                for row in generate(SIZES[args.size]):
                    output.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            return 0

        budgets = _read_object(args.budgets)
        ceilings = _numbers(budgets.get("p95_ms"), "p95_ms")
        regression_percent = _number(
            budgets.get("max_regression_percent"), "max_regression_percent"
        )
        baseline = (
            _numbers(_read_object(args.baseline).get("p95_ms"), "baseline p95_ms")
            if args.baseline is not None
            else None
        )
        if args.command == "run":
            timings = measure_reads(args.base_url, args.samples)
            report: dict[str, object] = {"samples_per_endpoint": args.samples}
        else:
            report = _read_object(args.results)
            timings = _numbers(report.get("p95_ms"), "result p95_ms")
        failures = budget_failures(timings, ceilings, regression_percent, baseline)
        report.update(p95_ms=timings, failures=failures)
        _write_report(args.output, report)
        return int(bool(failures))
    except (HTTPException, OSError, OverflowError, ValueError) as error:
        print(f"mantle-bench: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
