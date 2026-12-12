"""Run reproducible offline evaluations from local files."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from . import comparison, longmem
from .writer import (
    EvaluationInputError,
    WriterReplay,
    read_records,
    read_writer_cases,
    score_writer,
)


def _paths(args: argparse.Namespace, required: set[str], optional: set[str]) -> dict[str, Path]:
    permitted = required | optional
    config: dict[str, Path] = {}
    if args.config:
        values = json.loads(args.config.read_text(encoding="utf-8"))
        if not isinstance(values, dict) or not all(
            isinstance(v, str) and v.strip() for v in values.values()
        ):
            raise EvaluationInputError("Expected a JSON object of evaluation paths")
        config = {name: args.config.parent / path for name, path in values.items()}
    for key, path in vars(args).items():
        if key != "config" and isinstance(path, Path):
            if key in config:
                raise EvaluationInputError("Duplicate configuration option")
            config[key] = path
    if not required <= config.keys() <= permitted:
        raise EvaluationInputError("Missing or unexpected paths for this suite")
    return config


def _reference(path: Path | None) -> int:
    if path is None:
        return longmem.REFERENCE_PPM
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and (
        data.get("protocol"),
        data.get("sha256"),
        data.get("questions"),
    ) == (longmem.PROTOCOL, longmem.DIGEST, longmem.COUNT):
        previous = data.get("recall_ppm")
        if type(previous) is int and 0 <= previous <= 1_000_000:
            return previous
    raise EvaluationInputError("Incompatible LongMemEval reference report")


def _personal(path: Path) -> dict[str, object]:
    row = json.loads(path.read_text(encoding="utf-8"))
    metrics = row.get("metrics") if isinstance(row, dict) else None
    if not isinstance(metrics, dict) or not row.get("ended_at"):
        raise EvaluationInputError("Expected one completed personal evaluation")
    total = metrics.get("independent")
    hits = metrics.get("independent_hits")
    if type(total) is not int or type(hits) is not int or not 0 <= hits <= total:
        raise EvaluationInputError("No independent query counts on this run")
    return {
        "suite": "personal",
        "queries": total,
        "independent_hits": hits,
        "recall_at_5": hits / total if total else None,
        "ready": total >= 100,
        "passed": total >= 100 and hits * 5 >= total * 4,
    }


def main(
    argv: list[str] | None = None,
    *,
    rank: longmem.Rank | None = None,
    render: comparison.Render | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog="mantle-eval")
    commands = parser.add_subparsers(dest="command", required=True)
    fetch = commands.add_parser("fetch", help="Download and verify the pinned public dataset")
    fetch.add_argument("suite", choices=("longmemeval",))
    fetch.add_argument("--output", type=Path, required=True)
    run = commands.add_parser("run", help="Score a local evaluation")
    blind = commands.add_parser(
        "blind", help="Prepare a local, private ballot for 50 matched sessions"
    )
    blind.add_argument("suite", choices=("octopus",))
    for option in ("config", "replay", "ballot", "key", "tokenizer"):
        blind.add_argument("--" + option, type=Path)
    run.add_argument("suite", choices=("writer", "longmemeval", "personal", "octopus"))
    for name in (
        "config",
        "dataset",
        "previous",
        "cases",
        "replay",
        "report",
        "tokenizer",
        "key",
        "ballot",
    ):
        run.add_argument("--" + name, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "fetch":
            longmem.download(args.output)
            print(
                json.dumps({"suite": args.suite, "sha256": longmem.DIGEST, "bytes": longmem.SIZE})
            )
            return 0
        report: dict[str, object]
        if args.suite == "personal":
            report = _personal(_paths(args, {"report"}, set())["report"])
            print(json.dumps(report, sort_keys=True))
            return 0 if report["passed"] else 1
        if args.suite == "octopus":
            if render is None:
                raise EvaluationInputError("Use mantle-eval or python -m mantle.evaluate")
            paths = _paths(args, {"replay", "ballot", "key", "tokenizer"}, set())
            count = comparison.tokenizer(paths["tokenizer"])
            if args.command == "blind":
                comparison.prepare(paths["replay"], paths["ballot"], paths["key"], render, count)
                print(json.dumps({"suite": "octopus", "ballots": comparison.SESSIONS}))
                return 0
            report = comparison.compare(
                paths["replay"], paths["ballot"], paths["key"], render, count
            )
            print(json.dumps(report, sort_keys=True))
            return 0 if report["passed"] else 1
        if args.suite == "longmemeval":
            if rank is None:
                raise EvaluationInputError("Use mantle-eval or python -m mantle.evaluate")
            paths = _paths(args, {"dataset"}, {"previous"})
            previous = _reference(paths.get("previous"))
            metrics = longmem.evaluate(paths["dataset"], rank)
            report = metrics.report(previous)
            print(json.dumps(report, sort_keys=True))
            return 0 if report["passed"] else 1
        paths = _paths(args, {"cases", "replay"}, set())
        cases = read_writer_cases(paths["cases"])
        replay = read_records(paths["replay"], WriterReplay)
        writer = score_writer(cases, replay)
    except EvaluationInputError as error:
        return parser.error(str(error))
    except (ValueError, OSError):
        return parser.error("Cannot read evaluation input")
    print(
        json.dumps(
            {
                "suite": args.suite,
                **asdict(writer),
                "meets_operation_thresholds": writer.meets_operation_thresholds,
            },
            sort_keys=True,
        )
    )
    return 0 if writer.meets_operation_thresholds else 1


if __name__ == "__main__":
    raise SystemExit(main())
