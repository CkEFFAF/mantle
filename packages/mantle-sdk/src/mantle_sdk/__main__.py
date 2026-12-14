"""Command line: import a training log into a Mantle run.

    python -m mantle_sdk import runs/exp1/metrics.jsonl --project 3dssg --name exp1
    python -m mantle_sdk import out/trainer_state.json --project nlp --follow --pid 4242

``MANTLE_URL`` and ``MANTLE_TOKEN`` configure the server, as for ``mantle_sdk.init``.
"""

import argparse
import sys
from pathlib import Path

from ._ingest import FORMATS, alive, ingest, read_config
from ._run import MantleError, init


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mantle_sdk")
    commands = parser.add_subparsers(dest="command", required=True)
    imported = commands.add_parser("import", help="Import a JSON Lines, CSV or trainer log")
    imported.add_argument("path", type=Path)
    imported.add_argument("--project", required=True)
    imported.add_argument("--name", help="Run name (default: the log's folder name)")
    imported.add_argument("--format", choices=FORMATS, help="Default: from the file")
    imported.add_argument("--config", type=Path, help="JSON file of hyperparameters")
    imported.add_argument("--tag", action="append", default=[], dest="tags")
    imported.add_argument("--notes", default="")
    imported.add_argument("--follow", action="store_true", help="Keep reading as the job writes")
    imported.add_argument("--pid", type=int, help="With --follow: stop when this process exits")
    imported.add_argument("--poll", type=float, default=2.0, help="Seconds between reads")
    imported.add_argument(
        "--status",
        choices=("finished", "failed", "crashed"),
        default="finished",
        help="Status to close the run with",
    )
    args = parser.parse_args(argv)
    if not args.path.is_file():
        parser.error(f"{args.path} is not a file")
    if args.pid is not None and not args.follow:
        parser.error("--pid needs --follow")
    try:
        config = read_config(args.config) if args.config else None
    except (OSError, ValueError) as error:
        parser.error(f"Could not read the config: {error}")
    name = args.name or args.path.resolve().parent.name or args.path.stem
    try:
        run = init(args.project, name, config=config, tags=args.tags, notes=args.notes)
    except MantleError as error:
        print(f"mantle: {error}", file=sys.stderr)
        return 1
    status = args.status
    try:
        counts = ingest(
            run,
            args.path,
            fmt=args.format,
            follow=args.follow,
            keep_going=(lambda: alive(args.pid)) if args.pid is not None else (lambda: True),
            poll_s=max(0.2, args.poll),
        )
    except KeyboardInterrupt:
        counts = None
    except (OSError, ValueError) as error:
        print(f"mantle: {error}", file=sys.stderr)
        status = "failed"
        counts = None
    run.summary({"_import": {"file": args.path.name}})
    run.finish(status)
    if counts is not None:
        skipped = (
            f", skipped {counts.skipped_lines} unreadable lines" if counts.skipped_lines else ""
        )
        print(f"Imported {counts.records} records into {args.project}/{name}{skipped}.")
    return 0 if status == "finished" else 1


if __name__ == "__main__":
    sys.exit(main())
