"""Run reproducible offline evaluations from local files."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from .writer import (
    EvaluationInputError,
    WriterReplay,
    read_records,
    read_writer_cases,
    score_writer,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mantle-eval")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Score a recorded evaluation")
    run.add_argument("suite", choices=("writer",))
    run.add_argument("--cases", required=True, type=Path)
    run.add_argument("--replay", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        cases = read_writer_cases(args.cases)
        replay = read_records(args.replay, WriterReplay)
        report = score_writer(cases, replay)
    except EvaluationInputError as error:
        return parser.error(str(error))
    print(
        json.dumps(
            {
                "suite": args.suite,
                **asdict(report),
                "meets_operation_thresholds": report.meets_operation_thresholds,
            },
            sort_keys=True,
        )
    )
    return 0 if report.meets_operation_thresholds else 1


if __name__ == "__main__":
    raise SystemExit(main())
