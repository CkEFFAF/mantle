"""Command line: import a training log into a Mantle run.

    python -m mantle_sdk guide                 # the calls for a training script
    python -m mantle_sdk --help                # every command

    python -m mantle_sdk import runs/exp1/metrics.jsonl --project 3dssg --name exp1
    python -m mantle_sdk import out/trainer_state.json --project nlp --follow --pid 4242
    python -m mantle_sdk import metrics.json --run RUN_ID --step epoch   # into a run that exists
    python -m mantle_sdk run -- python train.py   # supervise: start, exit, errors, stalls

``MANTLE_URL`` and ``MANTLE_TOKEN`` configure the server, as for ``mantle_sdk.init``.
"""

from __future__ import annotations

import argparse
import math
import os
import sys
from pathlib import Path

from . import _run as sdk
from ._ingest import FORMATS, ImportRun, alive, ingest, read_config
from ._run import MantleError


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    from ._cli import GROUPS
    from ._cli import main as research

    first = argv[0] if argv else ""
    if first in ("", "-h", "--help", "help", "guide"):
        from ._guide import GUIDE, overview

        print(GUIDE if first == "guide" else overview(), end="")
        return 0 if argv else 2
    if (
        first == "run"
        and argv[1:2]
        and argv[1] in ("show", "metrics", "mark", "summary", "events", "diagnoses", "notices")
    ):
        return research(argv)
    if first == "run":
        from ._supervise import main as supervise

        rest = argv[1:]
        return supervise(rest[1:] if rest[:1] == ["--"] else rest)
    if first in GROUPS or first == "--scope" or first.startswith("--scope="):
        return research(argv)
    parser = argparse.ArgumentParser(prog="python -m mantle_sdk")
    commands = parser.add_subparsers(dest="command", required=True)
    imported = commands.add_parser("import", help="Import a JSON Lines, CSV or trainer log")
    imported.add_argument("path", type=Path)
    imported.add_argument("--project", help="Start a new run in this project")
    imported.add_argument(
        "--run", metavar="RUN_ID", help="Add to this run instead; its name and status stay"
    )
    imported.add_argument("--step", help="Field that counts the steps, such as epoch")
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
    if (args.run is None) == (args.project is None):
        parser.error("Give --project for a new run or --run for one that exists")
    if args.run and (args.name or args.config or args.tags or args.notes):
        parser.error("--run keeps the name, config, tags and notes of the run")
    if not args.path.is_file():
        parser.error(f"{args.path} is not a file")
    if args.pid is not None and not args.follow:
        parser.error("--pid needs --follow")
    if args.pid is not None and not 0 < args.pid < 2**31:
        parser.error("Invalid PID")
    if not math.isfinite(args.poll) or args.poll <= 0:
        parser.error("Invalid poll interval")
    config = None
    try:
        config = read_config(args.config) if args.config else None
    except (OSError, ValueError) as error:
        parser.error(f"Could not read the config: {error}")
    name = args.name or args.path.resolve().parent.name or args.path.stem
    try:
        url, token = os.getenv("MANTLE_URL"), os.getenv("MANTLE_TOKEN")
        if not url or not token or os.getenv("MANTLE_MODE", "").lower() == "disabled":
            raise MantleError("Import needs an enabled SDK with MANTLE_URL and MANTLE_TOKEN")
        run = ImportRun(
            sdk.http_transport(url, token),
            project=args.project or "",
            name=name,
            config=config,
            tags=args.tags,
            notes=args.notes,
            background=False,
            existing=args.run,
            keep=args.run is not None,
        )
    except (MantleError, ValueError) as error:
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
            step_key=args.step,
        )
        if not counts.records:
            raise ValueError("No metrics were imported")
        run.summary({"_import": {"file": args.path.name}})
    except KeyboardInterrupt:
        status = "failed"
        counts = None
    except (OSError, ValueError, MantleError, OverflowError, RecursionError) as error:
        print(f"mantle: {error}", file=sys.stderr)
        status = "failed"
        counts = None
    try:
        if args.run is None:
            run.finish(status)
    except (MantleError, ValueError) as error:
        print(f"mantle: {error}", file=sys.stderr)
        return 1
    if counts is not None:
        skipped = (
            f", skipped {counts.skipped_lines} unreadable lines" if counts.skipped_lines else ""
        )
        print(f"Imported {counts.records} records into {run.project}/{run.name}{skipped}.")
    return 0 if status == "finished" else 1


if __name__ == "__main__":
    sys.exit(main())
