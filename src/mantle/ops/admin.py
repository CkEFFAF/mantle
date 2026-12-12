"""Operator commands for a single Mantle installation."""

import argparse
import asyncio
import os
import sys
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Protocol

from pydantic import ValidationError

from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.secrets import SecretError, init_secrets, load_secrets
from mantle.core.settings import Settings

type DatabaseCheck = Callable[[str], Awaitable[bool]]


class OctopusExport(Protocol):
    def __call__(
        self,
        dsn: str,
        owner: int,
        output: Path,
        *,
        memory_source: str | None,
        memory_dsn: str | None,
        agents: tuple[str, ...],
        report: Path | None,
    ) -> None: ...


async def _doctor(settings: Settings, check_database: DatabaseCheck) -> int:
    failed = False
    try:
        load_secrets(settings.secrets_dir)
    except SecretError as error:
        print(f"Secrets: {error}", file=sys.stderr)
        failed = True
    else:
        print("Secrets: OK")

    if settings.database_url is None:
        print("Database: MANTLE_DATABASE_URL is not set.", file=sys.stderr)
        failed = True
    else:
        try:
            database_ready = await check_database(settings.database_url.get_secret_value())
        except (OSError, TimeoutError):
            database_ready = False
        if database_ready:
            print("Database: OK")
        else:
            print(
                "Database: the application role or current schema is unavailable.", file=sys.stderr
            )
            failed = True
    return int(failed)


def run_admin(
    check_database: DatabaseCheck,
    argv: Sequence[str] | None = None,
    *,
    octopus_export: OctopusExport | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog="mantle-admin")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init-secrets", help="Generate any missing identity keys")
    commands.add_parser(
        "init-device-ca", help="Initialize the instance device certificate authority"
    )
    commands.add_parser("doctor", help="Check the configured keys and database")
    imports = commands.add_parser("import", help="Build an offline import bundle")
    old = imports.add_subparsers(dest="recipe", required=True).add_parser(
        "octopus", help="Export one Octopus account"
    )
    old.add_argument(
        "--dsn",
        default=os.getenv("MANTLE_OCTOPUS_DSN"),
        help="Source PostgreSQL DSN (prefer MANTLE_OCTOPUS_DSN)",
    )
    old.add_argument("--user-id", type=int, required=True, help="Numeric account ID in Octopus")
    old.add_argument("--output", type=Path, required=True, help="New private JSONL file")
    old.add_argument(
        "--memory-source",
        choices=("shared", "separate"),
        help="Include private octop_memory atoms from the main or a separate PostgreSQL database",
    )
    old.add_argument(
        "--memory-agent",
        action="append",
        default=[],
        help="Limit memory to this private agent ID (repeatable, required for separate databases)",
    )
    old.add_argument("--report", type=Path, help="Private migration counts and review fingerprints")
    args = parser.parse_args(argv)
    if args.command == "import":
        if not args.dsn or args.user_id <= 0 or octopus_export is None:
            print("Provide the source DSN and a positive Octopus user ID.", file=sys.stderr)
            return 2
        separate = args.memory_source == "separate"
        memory_dsn = os.getenv("MANTLE_OCTOPUS_MEMORY_DSN") if separate else None
        if (args.memory_source and not args.report) or (
            args.memory_agent and not args.memory_source
        ):
            print("Memory export needs --memory-source and --report.", file=sys.stderr)
            return 2
        if separate and (not memory_dsn or not args.memory_agent):
            print("Provide MANTLE_OCTOPUS_MEMORY_DSN and --memory-agent.", file=sys.stderr)
            return 2
        try:
            octopus_export(
                args.dsn,
                args.user_id,
                args.output,
                memory_source=args.memory_source,
                memory_dsn=memory_dsn,
                agents=tuple(args.memory_agent),
                report=args.report,
            )
        except FileExistsError:
            print("Output already exists. Choose another file.", file=sys.stderr)
            return 1
        except Exception:
            print(
                "Cannot export that account. Check source access, schema, data and output.",
                file=sys.stderr,
            )
            return 1
        print("Created a private Octopus import bundle. Review it before uploading.")
        if args.report:
            print("Keep the review report separate. Use it on the completed import page.")
        return 0
    try:
        settings = Settings()
    except ValidationError:
        print("Mantle configuration is invalid.", file=sys.stderr)
        return 1
    if args.command == "doctor":
        return asyncio.run(_doctor(settings, check_database))

    try:
        if args.command == "init-device-ca":
            initialized = init_device_ca(settings.secrets_dir, SystemClock())
            print("Device CA initialized." if initialized else "Device CA already initialized.")
            return 0
        created = init_secrets(settings.secrets_dir)
    except SecretError as error:
        print(str(error), file=sys.stderr)
        return 1
    print(f"Initialized {len(created)} missing key files.")
    return 0
